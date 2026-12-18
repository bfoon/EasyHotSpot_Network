'use strict';
/* EHS Connect — the window: neighbours, saved boxes, the connect form, and one tab per connected box. */
const $ = (s, r = document) => r.querySelector(s);
const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const nb = new Map();           // discovered boxes by key
let saved = [];
let statusMap = {};
const tabs = new Map();         // key → {tab, view, webview, base}
let filter = '';

function ago(ms) {
  const s = Math.max(0, Math.round((Date.now() - ms) / 1000));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.round(s / 60)}m` : `${Math.round(s / 3600)}h`;
}
function upTime(sec) {
  if (sec == null) return '—';
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}
function matches(...vals) { return !filter || vals.join(' ').toLowerCase().includes(filter); }
function msg(el, text, kind = '') { el.textContent = text; el.className = 'msg ' + kind; }
function status(text) { $('#stLeft').textContent = text; }

/* ---------------- neighbours ---------------- */
function renderNeighbours(freshKey) {
  const rows = [...nb.values()].filter((b) => matches(b.name, b.from, b.mac, b.aid, b.hostname))
    .sort((a, b) => (a.name || '').localeCompare(b.name || ''));
  const savedKeys = new Set(saved.map((s) => s.aid || s.host));
  $('#nbCount').textContent = nb.size;
  $('#nbBody').innerHTML = rows.length ? rows.map((b) => `
    <tr data-key="${esc(b.key)}" class="${b.key === freshKey ? 'fresh' : ''}">
      <td><span class="dot ${Date.now() - b.seen < 75000 ? 'on' : ''}"></span></td>
      <td><b>${esc(b.name || b.hostname)}</b>${b.hostname && b.hostname !== b.name ? ` <small class="muted">${esc(b.hostname)}</small>` : ''}</td>
      <td class="mono">${esc(b.from)}</td><td class="mono">${esc(b.mac || '—')}</td>
      <td class="mono">${esc(b.aid || '—')}</td><td>${esc(b.version || '—')}</td><td>${upTime(b.uptime)}</td>
      <td class="muted">${ago(b.seen)}</td>
      <td>${savedKeys.has(b.aid || b.from) ? '★' : ''} <span class="lock" title="${b.fp ? 'HTTPS with the certificate it announced' : 'No certificate: plain HTTP'}">${b.fp ? '🔒' : ''}</span></td>
    </tr>`).join('') : `<tr class="empty"><td colspan="9">${nb.size ? 'Nothing matches the search.' :
      'No box answered yet. A box behind a router is found with "Find boxes behind a router".'}</td></tr>`;
  $('#nbSide').innerHTML = rows.slice(0, 30).map((b) => `
    <div class="item" data-key="${esc(b.key)}"><span class="dot on"></span>
      <div class="nm">${esc(b.name || b.hostname)}<small class="mono">${esc(b.from)}</small></div></div>`).join('');
}

function fillFromNeighbour(key) {
  const b = nb.get(key);
  if (!b) return;
  const s = saved.find((x) => (x.aid && x.aid === b.aid) || x.host === b.from);
  $('#fHost').value = b.from;
  $('#fName').value = (s && s.name) || b.name || '';
  $('#fGroup').value = (s && s.group) || '';
  $('#fUser').value = (s && s.username) || $('#fUser').value || 'admin';
  $('#fPass').value = '';
  $('#fRemember').checked = !!(s && s.remembered);
  $('#fPass').placeholder = s && s.remembered ? '(remembered)' : '•••••••';
  $('#fPass').focus();
}

/* ---------------- saved ---------------- */
async function loadSaved() {
  saved = await window.ehs.boxes();
  const groups = [...new Set(saved.map((s) => s.group).filter(Boolean))];
  $('#groups').innerHTML = groups.map((g) => `<option value="${esc(g)}">`).join('');
  renderSaved();
}

function renderSaved() {
  $('#savedCount').textContent = saved.length;
  const by = {};
  for (const s of saved.filter((x) => matches(x.name, x.host, x.group, x.aid))) (by[s.group || ''] = by[s.group || ''] || []).push(s);
  $('#saved').innerHTML = Object.keys(by).sort().map((g) => `${g ? `<div class="group">${esc(g)}</div>` : ''}` +
    by[g].map((s) => {
      const st = statusMap[s.key];
      return `<div class="item ${tabs.has(s.key) ? 'active' : ''}" data-saved="${esc(s.key)}" title="Double-click to connect">
        <span class="dot ${st ? (st.online ? 'on' : 'off') : ''}"></span>
        <div class="nm">${esc(s.name || s.host)}<small class="mono">${esc(s.host)}${st && st.online ? ' · up ' + upTime(st.uptime) : ''}</small></div>
        <span class="muted" title="${s.remembered ? 'Password remembered (encrypted)' : ''}">${s.remembered ? '🔑' : ''}</span></div>`;
    }).join('')).join('') || '<div class="group">None yet — connect to a box and it is kept here.</div>';
}

function fillFromSaved(key) {
  const s = saved.find((x) => x.key === key);
  if (!s) return null;
  $('#fHost').value = s.host; $('#fUser').value = s.username || 'admin'; $('#fName').value = s.name || '';
  $('#fGroup').value = s.group || ''; $('#fPass').value = ''; $('#fRemember').checked = !!s.remembered;
  $('#fPass').placeholder = s.remembered ? '(remembered)' : '•••••••';
  return s;
}

/* ---------------- connecting ---------------- */
async function connect(req) {
  const m = $('#connectMsg');
  const btn = $('#connect button[type=submit]');
  btn.disabled = true;
  msg(m, `Connecting to ${req.host}…`);
  status(`Connecting to ${req.host}…`);
  try {
    const r = await window.ehs.connect(req);
    msg(m, `Signed in as ${r.user.name} (${r.user.role}) over ${r.scheme.toUpperCase()}.`, 'ok');
    openTab(r);
    await loadSaved();
    status(`Connected to ${r.box.name}`);
  } catch (e) {
    const text = String((e && e.message) || e).replace(/^Error invoking remote method '[^']+': (Error: )?/, '');
    if (/certificate changed/.test(text)) {
      if (confirm(text + '\n\nTrust the new certificate of ' + req.host + '?')) {
        await window.ehs.trustNew(req.host, req.key);
        return connect(req);
      }
    }
    msg(m, text, 'bad');
    status('Not connected');
  } finally { btn.disabled = false; }
}

function openTab(r) {
  const key = r.box.key;
  if (tabs.has(key)) { const t = tabs.get(key); t.webview.loadURL(r.url); return select(key); }
  const tab = document.createElement('button');
  tab.className = 'tab';
  tab.dataset.tab = key;
  tab.innerHTML = `<span class="dot on"></span>${esc(r.box.name || r.box.host)}<span class="x" title="Disconnect">✕</span>`;
  $('#tabs').appendChild(tab);
  const view = $('#boxView').content.firstElementChild.cloneNode(true);
  view.dataset.key = key;
  const wv = document.createElement('webview');
  wv.setAttribute('partition', r.partition);
  wv.setAttribute('src', r.url);
  $('.wv-wrap', view).appendChild(wv);
  $('.who', view).textContent = `${r.user.name} · ${r.box.host} · ${r.scheme === 'https' ? '🔒 pinned' : 'HTTP'}`;
  view.addEventListener('click', (ev) => {
    const b = ev.target.closest('button');
    if (!b) return;
    if (b.dataset.go) wv.loadURL(r.base + b.dataset.go);
    else if (b.dataset.act === 'back' && wv.canGoBack()) wv.goBack();
    else if (b.dataset.act === 'fwd' && wv.canGoForward()) wv.goForward();
    else if (b.dataset.act === 'reload') wv.reload();
    else if (b.dataset.act === 'external') window.ehs.openExternal(wv.getURL());
  });
  wv.addEventListener('did-fail-load', (e) => {
    if (e.errorCode !== -3) status(`${r.box.name}: ${e.errorDescription || 'could not load'} (${e.validatedURL})`);
  });
  wv.addEventListener('page-title-updated', (e) => { tab.title = e.title; });
  $('.main').appendChild(view);
  tabs.set(key, { tab, view, webview: wv, base: r.base });
  select(key);
  renderSaved();
}

function select(key) {
  for (const t of document.querySelectorAll('.tab')) t.classList.toggle('active', t.dataset.tab === key);
  $('#home').classList.toggle('show', key === 'home');
  for (const [k, t] of tabs) t.view.classList.toggle('show', k === key);
}

function closeTab(key) {
  const t = tabs.get(key);
  if (!t) return;
  t.tab.remove(); t.view.remove(); tabs.delete(key);
  select('home');
  renderSaved();
}

/* ---------------- finding boxes behind routers ---------------- */
async function scan(range) {
  const m = $('#scanMsg');
  if (!range) return msg(m, 'Type a network, e.g. 10.10.10.0/29', 'bad');
  $('#btnScan').disabled = true;
  $('#scanBar').style.width = '0';
  msg(m, `Looking through ${range}…`);
  try {
    const found = await window.ehs.sweep(range);
    msg(m, found.length ? `Found ${found.length} box(es): ${found.map((f) => f.name || f.from).join(', ')}` :
      `No EasyHotSpot box answered in ${range}.`, found.length ? 'ok' : '');
    loadRanges();
  } catch (e) {
    msg(m, String(e.message || e).replace(/^Error invoking remote method '[^']+': (Error: )?/, ''), 'bad');
  } finally { $('#btnScan').disabled = false; }
}

async function loadRanges() {
  const s = await window.ehs.settings();
  const nets = await window.ehs.localNetworks();
  const ranges = [...new Set([...(s.ranges || []), '10.10.10.0/29', ...nets.map((n) => n.cidr)])];
  $('#ranges').innerHTML = ranges.map((r) => `<option value="${esc(r)}">`).join('');
  $('#localNets').innerHTML = ranges.slice(0, 8).map((r) => `<span class="chip" data-range="${esc(r)}">${esc(r)}</span>`).join('');
}

/* ---------------- wiring ---------------- */
function theme(t) {
  const dark = t === 'dark' || (t === 'auto' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.classList.toggle('dark', dark);
}

async function init() {
  const info = await window.ehs.info();
  $('#stRight').innerHTML = `EHS Connect ${esc(info.version)} · ${info.secure ? '<span class="secure">passwords encrypted by the system</span>' : 'no system key store: passwords are not remembered'}`;
  $('#fRemember').disabled = !info.secure;
  $('#secureNote').textContent = info.secure ? '(encrypted by Windows / Linux)' : '(not available on this computer)';
  const s = await window.ehs.settings();
  theme(s.theme || 'auto');

  for (const b of await window.ehs.neighbours()) nb.set(b.key, b);
  await loadSaved();
  renderNeighbours();
  loadRanges();

  window.ehs.onBox((b) => { const fresh = !nb.has(b.key); nb.set(b.key, b); renderNeighbours(fresh ? b.key : ''); });
  window.ehs.onDiscoveryError((e) => status('Discovery: ' + e + ' — boxes can still be found by address.'));
  window.ehs.onSweep(({ done, total }) => { $('#scanBar').style.width = `${Math.round((done / total) * 100)}%`; });
  window.ehs.onStatus((m) => { statusMap = m; renderSaved(); });
  setInterval(() => renderNeighbours(), 15000);

  $('#connect').addEventListener('submit', (e) => {
    e.preventDefault();
    const s0 = saved.find((x) => x.host === $('#fHost').value.trim());
    connect({ host: $('#fHost').value.trim(), username: $('#fUser').value.trim(), password: $('#fPass').value,
              name: $('#fName').value.trim(), group: $('#fGroup').value.trim(), remember: $('#fRemember').checked,
              key: s0 && s0.key });
  });
  $('#btnSave').addEventListener('click', async () => {
    const host = $('#fHost').value.trim();
    if (!host) return msg($('#connectMsg'), 'Type the box address first.', 'bad');
    await window.ehs.saveBox({ host, username: $('#fUser').value.trim(), name: $('#fName').value.trim() || host,
                               group: $('#fGroup').value.trim(),
                               ...($('#fRemember').checked && $('#fPass').value ? { password: $('#fPass').value } : {}) });
    msg($('#connectMsg'), 'Saved.', 'ok');
    loadSaved();
  });
  $('#btnBrowser').addEventListener('click', () => { const h = $('#fHost').value.trim(); if (h) window.ehs.openExternal(`http://${h}/`); });
  $('#btnScan').addEventListener('click', () => scan($('#scanRange').value.trim()));
  $('#scanRange').addEventListener('keydown', (e) => { if (e.key === 'Enter') scan(e.target.value.trim()); });
  $('#localNets').addEventListener('click', (e) => { const c = e.target.closest('.chip'); if (c) { $('#scanRange').value = c.dataset.range; scan(c.dataset.range); } });
  $('#btnRefresh').addEventListener('click', () => { window.ehs.ask(); status('Asked the network who is there…'); });
  $('#btnTheme').addEventListener('click', async () => {
    const cur = (await window.ehs.settings()).theme || 'auto';
    const next = { auto: 'dark', dark: 'light', light: 'auto' }[cur];
    await window.ehs.setSettings({ theme: next }); theme(next); status(`Theme: ${next}`);
  });
  $('#search').addEventListener('input', (e) => { filter = e.target.value.trim().toLowerCase(); renderNeighbours(); renderSaved(); });

  $('#nbBody').addEventListener('click', (e) => { const tr = e.target.closest('tr[data-key]'); if (tr) fillFromNeighbour(tr.dataset.key); });
  $('#nbBody').addEventListener('dblclick', (e) => { const tr = e.target.closest('tr[data-key]'); if (tr) { fillFromNeighbour(tr.dataset.key); $('#fPass').focus(); } });
  $('#nbSide').addEventListener('click', (e) => { const it = e.target.closest('[data-key]'); if (it) { select('home'); fillFromNeighbour(it.dataset.key); } });
  $('#saved').addEventListener('click', (e) => {
    const it = e.target.closest('[data-saved]');
    if (!it) return;
    if (tabs.has(it.dataset.saved)) return select(it.dataset.saved);
    select('home'); fillFromSaved(it.dataset.saved);
  });
  $('#saved').addEventListener('dblclick', (e) => {
    const it = e.target.closest('[data-saved]');
    if (!it) return;
    const s = fillFromSaved(it.dataset.saved);
    if (s && s.remembered) connect({ host: s.host, username: s.username, password: '', key: s.key, name: s.name, group: s.group });
  });
  $('#saved').addEventListener('contextmenu', async (e) => {
    const it = e.target.closest('[data-saved]');
    if (!it) return;
    e.preventDefault();
    const s = saved.find((x) => x.key === it.dataset.saved);
    if (s && confirm(`Forget ${s.name || s.host}${s.remembered ? ' and its remembered password' : ''}?`)) {
      await window.ehs.removeBox(s.key); loadSaved();
    }
  });
  $('#tabs').addEventListener('click', (e) => {
    const t = e.target.closest('.tab');
    if (!t) return;
    if (e.target.classList.contains('x')) closeTab(t.dataset.tab); else select(t.dataset.tab);
  });
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); $('#search').focus(); }
    if (e.key === 'F5') { e.preventDefault(); window.ehs.ask(); }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'w') {
      const a = document.querySelector('.tab.active');
      if (a && a.dataset.tab !== 'home') { e.preventDefault(); closeTab(a.dataset.tab); }
    }
  });
  select('home');
  status('Looking for EasyHotSpot boxes on this network…');
}

init();
