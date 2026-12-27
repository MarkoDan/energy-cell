const FALLBACK_PRICE = 14.50;
let PRICE_PER_LITER = FALLBACK_PRICE;
let user = null;   // { code, token, cred, needsOnboarding }
const $ = id => document.getElementById(id);

const VIEWS = ['oversigt', 'historik', 'forbrug', 'konto/profil', 'konto/pinkode', 'konto/adgangskode'];

// ---------- price ----------
fetch('/payments/price')
  .then(r => r.json())
  .then(d => {
    PRICE_PER_LITER = parseFloat(d.price_per_liter_dkk) || FALLBACK_PRICE;
    $('price-pill').textContent = PRICE_PER_LITER.toFixed(2);
    updateTotal();
  })
  .catch(() => { $('price-pill').textContent = FALLBACK_PRICE.toFixed(2); });

// ---------- session / token plumbing ----------
function authHeaders() {
  return { 'Authorization': 'Bearer ' + (user ? user.token : ''), 'Content-Type': 'application/json' };
}

function saveSession() {
  if (user) sessionStorage.setItem('dod_session', JSON.stringify(user));
  else sessionStorage.removeItem('dod_session');
}

function restoreSession() {
  try {
    const s = sessionStorage.getItem('dod_session');
    if (s) user = JSON.parse(s);
  } catch { user = null; }
}

function forceLogout() {
  user = null;
  saveSession();
  $('app').classList.add('hidden');
  $('login-view').classList.remove('hidden');
  location.hash = '';
}

async function apiFetch(url, options = {}) {
  const r = await fetch(url, {
    ...options,
    headers: { ...authHeaders(), ...(options.headers || {}) }
  });
  if (r.status === 401) {          // token died -> back to login
    forceLogout();
    throw new Error('session expired');
  }
  return r;
}

// ---------- login (dual-mode: one credential field) ----------
$('login').addEventListener('click', async () => {
  $('login-error').textContent = '';
  const code = $('code').value.trim();
  const cred = $('pin').value.trim();
  if (!code || !cred) {
    $('login-error').textContent = 'Indtast lejlighedskode og pinkode/adgangskode.';
    return;
  }
  try {
    const r = await fetch('/users/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ apartment_code: code, pin: cred, password: cred })
    });
    const d = await r.json();
    if (!r.ok) {
      $('login-error').textContent = d.detail || ('Fejl: HTTP ' + r.status);
      return;
    }
    user = { code, token: d.token, cred, needsOnboarding: d.needs_onboarding };
    saveSession();
    if (d.needs_onboarding) {
      $('login-view').classList.add('hidden');
      $('onboarding-view').classList.remove('hidden');
    } else {
      await refreshDashboard();
    }
  } catch {
    $('login-error').textContent = 'Kunne ikke kontakte serveren.';
  }
});

async function refreshDashboard() {
  try {
    const r = await apiFetch('/users/summary');
    const d = await r.json();
    if (!r.ok) {
      $('login-error').textContent = d.detail || ('Fejl: HTTP ' + r.status);
      return;
    }
    if (!d.full_name || !d.email) {          // belt-and-braces: letter state
      $('login-view').classList.add('hidden');
      $('onboarding-view').classList.remove('hidden');
      return;
    }
    renderDashboard(d);
    if (!location.hash) location.hash = '#/oversigt';
    route();
  } catch { /* apiFetch already handled 401; network error: */ }
}

function renderDashboard(d) {
  $('login-view').classList.add('hidden');
  $('app').classList.remove('hidden');

  $('apt-code').textContent = user.code;
  $('balance').textContent = d.balance_liters.toFixed(2);
  $('balance-kr').textContent = (d.balance_liters * PRICE_PER_LITER).toFixed(2);

  $('pf-name').textContent = d.full_name || '–';
  $('pf-email').textContent = d.email || '–';
  $('pf-code').textContent = user.code;
  $('pf-balance').textContent = d.balance_liters.toFixed(2) + ' L';

  const tbody = $('history-body');
  tbody.innerHTML = '';
  for (const t of d.recent_transactions) {
    const date = new Date(t.created_at).toLocaleString('da-DK',
      { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
    const isDep = t.type === 'DEPOSIT';
    const tr = document.createElement('tr');
    tr.innerHTML =
      '<td>' + date + '</td>' +
      '<td><span class="badge ' + (isDep ? 'dep">Indbetaling' : 'tap">Tapning') + '</span></td>' +
      '<td class="' + (isDep ? 'pos">+' : 'neg">') + t.amount_liters.toFixed(2) + '</td>' +
      '<td>' + t.balance_after.toFixed(2) + '</td>';
    tbody.appendChild(tr);
  }
  updateTotal();
}

// ---------- router ----------
window.addEventListener('hashchange', route);
function route() {
  if (!user) {
    forceLogout();
    return;
  }
  let h = location.hash.replace(/^#\//, '') || 'oversigt';
  if (!VIEWS.includes(h)) h = 'oversigt';

  document.querySelectorAll('.view').forEach(v => v.classList.add('hidden'));
  $('view-' + h.replace('/', '-')).classList.remove('hidden');
  document.querySelectorAll('.nav-item').forEach(a =>
    a.classList.toggle('active', a.dataset.route === h));

  closeSidebar();
  if (h === 'forbrug') loadUsage();
  window.scrollTo(0, 0);
}

// ---------- sidebar (mobile) ----------
function openSidebar()  { $('sidebar').classList.add('open'); $('scrim').classList.remove('hidden'); }
function closeSidebar() { $('sidebar').classList.remove('open'); $('scrim').classList.add('hidden'); }
$('menu-btn').addEventListener('click', openSidebar);
$('scrim').addEventListener('click', closeSidebar);

// ---------- buy ----------
function updateTotal() {
  const liters = parseFloat($('liters').value) || 0;
  $('total').textContent = (liters * PRICE_PER_LITER).toFixed(2) + ' kr';
  document.querySelectorAll('.chip').forEach(c =>
    c.classList.toggle('active', parseFloat(c.dataset.liters) === liters));
}
$('liters').addEventListener('input', updateTotal);
document.querySelectorAll('.chip').forEach(c =>
  c.addEventListener('click', () => { $('liters').value = c.dataset.liters; updateTotal(); }));

$('buy').addEventListener('click', async () => {
  $('buy-error').textContent = '';
  const liters = parseFloat($('liters').value);
  if (!(liters > 0)) { $('buy-error').textContent = 'Antal liter skal være over 0.'; return; }
  const btn = $('buy');
  btn.disabled = true; btn.textContent = 'Sender...';
  try {
    const r = await apiFetch('/payments/checkout', {
      method: 'POST',
      body: JSON.stringify({ liters })
    });
    const d = await r.json();
    if (r.ok && d.checkout_url) { window.location.href = d.checkout_url; }
    else { $('buy-error').textContent = d.detail || ('Fejl: HTTP ' + r.status); }
  } catch {
    if (user) $('buy-error').textContent = 'Kunne ikke kontakte serveren.';
  } finally {
    btn.disabled = false; btn.textContent = 'Gå til betaling';
  }
});

// ---------- usage chart ----------
async function loadUsage() {
  try {
    const r = await apiFetch('/users/usage');
    if (!r.ok) return;
    const d = await r.json();
    renderChart(d.usage);
  } catch { /* 401 handled in apiFetch; chart stays empty otherwise */ }
}

function renderChart(rows) {
  const chart = $('chart');
  chart.innerHTML = '';
  if (!rows.length) { $('usage-empty').classList.remove('hidden'); return; }
  $('usage-empty').classList.add('hidden');
  const max = Math.max(...rows.map(r => r.liters), 0.1);
  for (const r of rows) {
    const col = document.createElement('div');
    col.className = 'bar-col';
    const bar = document.createElement('div');
    bar.className = 'bar';
    bar.style.height = Math.max(2, (r.liters / max) * 100) + '%';
    bar.title = r.date + ': ' + r.liters.toFixed(2) + ' L';
    const lbl = document.createElement('div');
    lbl.className = 'bar-label';
    lbl.textContent = r.date.slice(8);
    col.appendChild(bar); col.appendChild(lbl);
    chart.appendChild(col);
  }
}

// ---------- change pin (keypad PIN) ----------
$('change-pin').addEventListener('click', async () => {
  const msg = $('pin-msg');
  msg.className = 'err'; msg.textContent = '';
  const nw = $('pin-new').value.trim();
  const rep = $('pin-repeat').value.trim();
  if (!nw || !rep) { msg.textContent = 'Udfyld begge felter.'; return; }
  if (nw !== rep) { msg.textContent = 'De nye pinkoder er ikke ens.'; return; }
  if (!/^\d{4,6}$/.test(nw)) { msg.textContent = 'Pinkoden skal være 4-6 cifre.'; return; }

  const btn = $('change-pin');
  btn.disabled = true;
  try {
    const r = await apiFetch('/users/change-pin', {
      method: 'POST',
      body: JSON.stringify({ new_pin: nw })
    });
    const d = await r.json();
    if (r.ok) {
      $('pin-current').value = $('pin-new').value = $('pin-repeat').value = '';
      msg.className = 'ok'; msg.textContent = 'Pinkode skiftet.';
    } else {
      msg.textContent = d.detail || ('Fejl: HTTP ' + r.status);
    }
  } catch {
    if (user) msg.textContent = 'Kunne ikke kontakte serveren.';
  } finally {
    btn.disabled = false;
  }
});

// ---------- change password ----------
$('change-password').addEventListener('click', async () => {
  const msg = $('pw-msg');
  msg.className = 'err'; msg.textContent = '';
  const current = $('pw-current').value;
  const nw = $('pw-new').value;
  const rep = $('pw-repeat').value;
  if (!current || !nw || !rep) { msg.textContent = 'Udfyld alle felter.'; return; }
  if (nw !== rep) { msg.textContent = 'Adgangskoderne er ikke ens.'; return; }
  if (!(nw.length >= 8 && nw.length <= 72)) { msg.textContent = 'Adgangskoden skal være 8-72 tegn.'; return; }

  const btn = $('change-password');
  btn.disabled = true;
  try {
    const r = await apiFetch('/users/change-password', {
      method: 'POST',
      body: JSON.stringify({ current_password: current, new_password: nw })
    });
    const d = await r.json();
    if (r.ok) {
      $('pw-current').value = $('pw-new').value = $('pw-repeat').value = '';
      msg.className = 'ok'; msg.textContent = 'Adgangskode skiftet.';
    } else {
      msg.textContent = d.detail || ('Fejl: HTTP ' + r.status);
    }
  } catch {
    if (user) msg.textContent = 'Kunne ikke kontakte serveren.';
  } finally {
    btn.disabled = false;
  }
});

// ---------- logout ----------
$('logout').addEventListener('click', async () => {
  try { await apiFetch('/users/logout', { method: 'DELETE' }); } catch { /* session may already be dead */ }
  user = null;
  saveSession();
  location.hash = '';
  $('app').classList.add('hidden');
  $('login-view').classList.remove('hidden');
  $('pin').value = '';
});

// ---------- first-login onboarding ----------
$('complete-profile').addEventListener('click', async () => {
  const err = $('on-error');
  err.textContent = '';
  const name = $('on-name').value.trim();
  const email = $('on-email').value.trim();
  const nw = $('on-pin-new').value.trim();
  const rep = $('on-pin-repeat').value.trim();
  const pw = $('on-password').value;
  if (!name || !email) { err.textContent = 'Udfyld navn og email.'; return; }
  if (nw !== rep) { err.textContent = 'Pinkoderne er ikke ens.'; return; }
   if (!/^\d{4,6}$/.test(nw)) { msg.textContent = 'Pinkoden skal være 4-6 cifre.'; return; }
  if (!(pw.length >= 8 && pw.length <= 72)) { err.textContent = 'Adgangskoden skal være 8-72 tegn.'; return; }

  const btn = $('complete-profile');
  btn.disabled = true;
  try {
    const r = await fetch('/users/complete-profile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        apartment_code: user.code,
        temp_pin: user.cred,        // the letter PIN they just logged in with
        full_name: name,
        email: email,
        new_pin: nw,
        password: pw
      })
    });
    const d = await r.json();
    if (!r.ok) { err.textContent = d.detail || ('Fejl: HTTP ' + r.status); return; }
    user.cred = nw;
    user.needsOnboarding = false;
    saveSession();
    $('onboarding-view').classList.add('hidden');
    await refreshDashboard();
  } catch {
    err.textContent = 'Kunne ikke kontakte serveren.';
  } finally {
    btn.disabled = false;
  }
});

// ---------- restore session on refresh ----------
restoreSession();
if (user) {
  if (user.needsOnboarding) {
    $('login-view').classList.add('hidden');
    $('onboarding-view').classList.remove('hidden');
  } else {
    refreshDashboard();
  }
}

// Support chat

const chatBody = $('chat-body');
let chatOpen = false;

function chatToggle(open) {
  chatOpen = open;
  $('chat-panel').classList.toggle('hidden', !open);
  $('chat-fab').classList.toggle('hidden', open);
  if (open) $('chat-input').focus();
}

$('chat-fab').addEventListener('click', () => chatToggle(true));
$('chat-close').addEventListener('click', () => chatToggle(false));

function chatBubble(text, me) {
  const div = document.createElement('div');
  div.className = 'chat-bubble ' + (me ? 'me' : 'bot');
  div.textContent = text;
  chatBody.appendChild(div);
  chatBody.scrollTop = chatBody.scrollHeight;
  return div;
}

async function chatSend() {
  const q = $('chat-input').value.trim();
  if (!q) return;
  $('chat-input').value = '';
  chatBubble(q, true);
  const thinking = chatBubble('Skriver...', false);

  try {
    const r = await apiFetch('/ai/chat', {
      method: 'POST',
      body: JSON.stringify({ question: q })
    });
    const d = await r.json();
    thinking.textContent = (r.ok && d.answer) ? d.answer
      : 'Der opstod en fejl – prøv igen.';
  } catch {
    thinking.textContent = user
      ? 'Kunne ikke kontakte serveren.'
      : 'Du er blevet logget ud.';
  }
}
$('chat-send').addEventListener('click', chatSend);
$('chat-input').addEventListener('keydown', e => {
  if (e.key === 'Enter') chatSend();
});