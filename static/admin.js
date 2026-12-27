const $ = id => document.getElementById(id);
let TOKEN = null;
let pollTimer = null;

// ---------- token plumbing ----------
function authHeaders() {
  return { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + (TOKEN || '') };
}

async function apiFetch(url, options = {}) {
  const r = await fetch(url, {
    ...options,
    headers: { ...authHeaders(), ...(options.headers || {}) }
  });
  if (r.status === 401 || r.status === 403) {   // token dead or not admin
    adminLogout();
    throw new Error('session expired');
  }
  return r;
}

function adminLogout() {
  TOKEN = null;
  sessionStorage.removeItem('dod_admin_token');
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  $('admin-app').classList.add('hidden');
  $('login-view').classList.remove('hidden');
  $('logout').style.display = 'none';
  $('conn-pill').textContent = 'Afventer login';
  $('admin-password').value = '';
}

// ---------- gate ----------
$('connect').addEventListener('click', async () => {
  $('login-error').textContent = '';
  const email = $('admin-email').value.trim();
  const password = $('admin-password').value;
  if (!email || !password) { $('login-error').textContent = 'Udfyld email og adgangskode.'; return; }

  const btn = $('connect');
  btn.disabled = true;
  try {
    const r = await fetch('/admin/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password })
    });
    const d = await r.json();
    if (!r.ok) {
      $('login-error').textContent = d.detail || ('Fejl: HTTP ' + r.status);
      return;
    }
    TOKEN = d.token;
    sessionStorage.setItem('dod_admin_token', TOKEN);
    enterAdmin();
  } catch {
    $('login-error').textContent = 'Kunne ikke kontakte serveren.';
  } finally {
    btn.disabled = false;
  }
});

function enterAdmin() {
  $('login-view').classList.add('hidden');
  $('admin-app').classList.remove('hidden');
  $('logout').style.display = '';
  $('conn-pill').textContent = 'Forbundet';
  Promise.all([loadOverview(), loadSessions(), loadConfig()]);
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(() => { loadOverview(); loadSessions(); }, 5000);
}

$('logout').addEventListener('click', adminLogout);

// ---------- restore session on refresh ----------
(function restoreSession() {
  const t = sessionStorage.getItem('dod_admin_token');
  if (t) { TOKEN = t; enterAdmin(); }   // first apiFetch with a bad token bounces to the gate
})();

// ---------- overview ----------
async function loadOverview() {
  try {
    const r = await apiFetch('/admin/overview');
    const d = await r.json();
    const active = Array.isArray(d.active_sessions) ? d.active_sessions.length : (d.active_sessions || 0);
    const stats = [
      ['Leveret i dag', (d.today_liters ?? 0).toFixed(1) + ' L'],
      ['Leveret i alt', (d.total_delivered_liters ?? 0).toFixed(1) + ' L'],
      ['Omsætning', (d.revenue_dkk ?? 0).toFixed(2) + ' kr'],
      ['Aktive tapninger', active],
      ['Afbrudte', d.aborted_sessions ?? 0],
    ];
    $('stats').innerHTML = stats.map(s =>
      '<div class="stat"><div class="label">' + s[0] + '</div><div class="num">' + s[1] + '</div></div>').join('');

    if (d.tank) {
      $('tank-level').textContent = d.tank.level_liters.toFixed(0);
      $('tank-cap').textContent = d.tank.capacity_liters.toFixed(0);
      $('tank-fill').style.width = Math.min(100, d.tank.level_liters / d.tank.capacity_liters * 100) + '%';
    }
    return true;
  } catch { return false; }
}

// ---------- sessions ----------
async function loadSessions() {
  try {
    const r = await apiFetch('/admin/sessions?status=ACTIVE');
    if (!r.ok) return;
    const rows = (await r.json()).sessions;
    const tbody = $('sessions-body');
    tbody.innerHTML = '';
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="sub">Ingen aktive tapninger</td></tr>';
      return;
    }
    for (const s of rows) {
      const tr = document.createElement('tr');
      const start = new Date(s.started_at).toLocaleString('da-DK',
        { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
      tr.innerHTML = '<td>' + s.id + '</td><td>' + s.apartment_code + '</td><td>' +
        s.requested_liters + ' L</td><td>' + parseFloat(s.delivered_liters).toFixed(2) +
        ' L</td><td>' + start + '</td>';
      const td = document.createElement('td');
      const btn = document.createElement('button');
      btn.className = 'primary';
      btn.textContent = 'Afslut tvungent';
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        try {
          await apiFetch('/admin/sessions/' + s.id + '/force-close', { method: 'POST' });
        } catch { /* 401 handled in apiFetch */ }
        loadSessions(); loadOverview();
      });
      td.appendChild(btn);
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
  } catch { /* keep old list */ }
}

// ---------- config ----------
async function loadConfig() {
  try {
    const r = await apiFetch('/admin/config');
    if (!r.ok) return;
    const d = await r.json();
    const cfg = d.config || d;               // both shapes tolerated
    const list = $('cfg-list');
    list.innerHTML = '';
    for (const k of Object.keys(cfg).sort()) {
      const row = document.createElement('div');
      row.className = 'cfg-row';
      const key = document.createElement('input');
      key.value = k; key.disabled = true;
      const val = document.createElement('input');
      val.value = cfg[k];
      const btn = document.createElement('button');
      btn.className = 'primary rowbtn';
      btn.textContent = 'Gem';
      btn.addEventListener('click', async () => {
        $('cfg-msg').textContent = '';
        try {
          const rr = await apiFetch('/admin/config', {
            method: 'POST',
            body: JSON.stringify({ cfg_key: k, cfg_value: val.value })
          });
          $('cfg-msg').textContent = rr.ok ? '' : ('Gem fejlede: HTTP ' + rr.status);
        } catch { /* bounced to gate */ }
      });
      row.appendChild(key); row.appendChild(val); row.appendChild(btn);
      list.appendChild(row);
    }
  } catch { }
}

// ---------- tank refill ----------
$('refill').addEventListener('click', async () => {
  $('refill-msg').textContent = '';
  const liters = parseFloat($('refill-liters').value);
  if (!(liters > 0)) { $('refill-msg').textContent = 'Indtast antal liter.'; return; }
  try {
    const r = await apiFetch('/admin/tank/refill', {
      method: 'POST',
      body: JSON.stringify({ liters })
    });
    const d = await r.json();
    if (r.ok) {
      $('refill-liters').value = '';
      $('tank-level').textContent = d.tank_level_liters.toFixed(0);
      $('tank-fill').style.width = (d.tank_level_liters / d.tank_capacity_liters * 100) + '%';
    } else {
      $('refill-msg').textContent = d.detail || ('Fejl: HTTP ' + r.status);
    }
  } catch { /* bounced to gate */ }
});

// ---------- unlock ----------
$('unlock').addEventListener('click', async () => {
  $('unlock-msg').textContent = '';
  const id = parseInt($('unlock-id').value);
  if (!id) { $('unlock-msg').textContent = 'Indtast bruger-ID.'; return; }
  try {
    const r = await apiFetch('/admin/users/' + id + '/unlock', { method: 'POST' });
    if (r.ok) { $('unlock-msg').textContent = ''; $('unlock-id').value = ''; }
    else $('unlock-msg').textContent = (await r.json()).detail || ('Fejl: HTTP ' + r.status);
  } catch { /* bounced to gate */ }
});