'use strict';
/* The window: Home on the left, then one tab for each app and each file you open. */
const $ = (s, r = document) => r.querySelector(s), E = window.ehs, esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const img = (k) => `<img src="icons/${esc(k)}.svg" alt="">`, X = '<svg viewBox="0 0 24 24"><path d="M5 5l14 14M19 5L5 19"/></svg>', fail = (e) => String((e && e.message) || e).replace(/^Error invoking remote method '[^']+': (\w*Error: )?/, '');
const HOME = '/files/apps/'; let S = { box: null }, tabs = [], at = null, shut = [], sat = '';
if (E.platform === 'win32') document.body.classList.add('win');
let tt = 0; const said = new Map(); function toast(text, acts = [], long) { if (Date.now() - (said.get(text) || 0) < 20000 && !acts.length && !document.querySelector('dialog[open]')) return; said.set(text, Date.now()); const t = $('#toast'); t.textContent = ''; const s = document.createElement('span'); s.textContent = text; t.append(s); acts.forEach(([l, f]) => { const b = document.createElement('button'); b.textContent = l; b.onclick = () => { t.classList.remove('on'); f(); }; t.append(b); }); t.classList.add('on'); clearTimeout(tt); tt = setTimeout(() => t.classList.remove('on'), long || acts.length ? 9000 : 4000); }

// ------------------------------------------------------------------ tabs
function add(o, before) {
  const T = { key: o.key, app: o.app || 'file', name: o.name || '', path: o.path, w: null, el: document.createElement('div'), v: document.createElement('div') };
  T.el.className = `tab${o.key === 'home' ? ' home' : ''}`; T.el.setAttribute('role', 'tab'); T.el.tabIndex = 0; T.el.draggable = o.key !== 'home'; T.v.className = 'v';
  T.el.innerHTML = o.key === 'home' ? img('home') : `${img(T.app)}<b></b><button class="x" tabindex="-1" aria-label="Close">${X}</button>`; T.el._t = T;
  const i = before ? tabs.indexOf(before) + 1 : tabs.length; tabs.splice(i, 0, T); $('#tabs').insertBefore(T.el, $('#tabs').children[i] || null); $('#views').append(T.v); paint(T); return T;
}
function paint(T) { const n = T.key === 'home' ? 'Home' : T.name || 'Opening'; T.el.title = n; T.el.classList.toggle('on', T === at); T.el.setAttribute('aria-selected', T === at); if (T.key !== 'home') { $('b', T.el).textContent = n; const i = $('img', T.el), s = `icons/${T.app}.svg`; if (i.getAttribute('src') !== s) i.src = s; } }
const clean = (t) => String(t || '').replace(/ · (EasyHotSpot|EasyOffice|Docs|Sheets|Slides|Studio)$/, '').trim();
function page(T) {
  const w = T.w = document.createElement('webview'); T.v.innerHTML = `<div class="w">${img(T.key === 'home' ? 'home' : T.app)}</div>`; T.ok = false;
  w.setAttribute('partition', S.box.partition); w.setAttribute('allowpopups', ''); w.setAttribute('plugins', ''); w.setAttribute('src', S.box.base + T.path); T.v.append(w); w.addEventListener('did-attach', () => { try { T.id = w.getWebContentsId(); } catch { /* */ } });
  const where = (u) => { if (/^https?:/.test(u)) { const x = new URL(u); T.path = x.pathname + x.search; if (/^(file|plan|form|meeting):/.test(T.key)) T.key = ITEM(T.path) || T.key; keep(); } };
  w.addEventListener('did-navigate', (e) => { where(e.url); T.moved = true; }); w.addEventListener('did-navigate-in-page', (e) => e.isMainFrame && where(e.url));
  w.addEventListener('dom-ready', async () => {
    T.id = w.getWebContentsId(); if (T.w !== w) return;
    // a page process that started without the browser's own styles shows a jumble: a fresh one takes its place, once
    const ok = await w.executeJavaScript('getComputedStyle(document.head).display==="none"').catch(() => true); if (!ok && !T.healed) { T.healed = true; w.remove(); return setTimeout(() => tabs.includes(T) && page(T), 400); }
    if (T.moved) $('.w', T.v)?.remove(); T.ok = true; if (T === at && !$('dialog[open]') && $('#pop').hidden) w.focus();
  });
  w.addEventListener('did-start-loading', () => { try { T.id = w.getWebContentsId(); } catch { /* not there yet */ } T.el.classList.add('busy'); }); w.addEventListener('did-stop-loading', () => T.el.classList.remove('busy'));
  w.addEventListener('page-title-updated', (e) => { if (T.key === 'home' || !e.explicitSet && !e.title) return; const n = clean(e.title); if (n && !/^https?:|^\d+\.\d+/.test(n)) { if (!T.key.startsWith('app:')) { T.name = n; if (T.app === 'file') T.app = /\.pdf$/i.test(n) ? 'pdf' : /\.(png|jpe?g|gif|webp|bmp|svg|heic)$/i.test(n) ? 'image' : /\.(mp4|webm|mov|mkv|avi)$/i.test(n) ? 'video' : 'file'; } paint(T); keep(); } });
  w.addEventListener('close', () => close(T, true)); w.addEventListener('focus', pop);
}
function select(T) { if (!T) return; at = T; if (!T.w && S.box) page(T); tabs.forEach((x) => { x.v.classList.toggle('on', x === T); paint(x); }); T.el.scrollIntoView({ block: 'nearest', inline: 'nearest' }); if (T.w && T.ok) T.w.focus(); keep(); }
function open(o) {
  if (o.key === 'home') return select(tabs[0]);
  let T = tabs.find((t) => t.key === o.key); if (T) { if (o.path && T.path !== o.path && /^(app|page):/.test(o.key) && T.w) T.w.loadURL(S.box.base + o.path).catch(() => {}); else if (!T.w && o.path) T.path = o.path; return select(T); }
  const from = tabs.find((t) => t.id === o.from && t.key !== 'home'); T = add(o, from); select(T);
}
async function close(T, sure) {
  if (!T || T.key === 'home' || !tabs.includes(T)) return; if (!sure && T.w && T.id && !(await E.closing(T.id))) return;
  const i = tabs.indexOf(T); if (i < 0) return; tabs.splice(i, 1); T.el.remove(); T.v.remove(); shut.push({ key: T.key, app: T.app, name: T.name, path: T.path }); if (T === at) select(tabs[i] || tabs[i - 1]); keep();
}
let kt = 0; const keep = () => { clearTimeout(kt); kt = setTimeout(() => S.box && S.in && E.tabs({ at: tabs.indexOf(at), rows: tabs.slice(1).filter((t) => t.path).map(({ key, app, name, path }) => ({ key, app, name, path })) }), 500); };
const wipe = () => { tabs.forEach((t) => { t.el.remove(); t.v.remove(); }); tabs = []; at = null; };

const bar = $('#tabs'); bar.onclick = (e) => { const t = e.target.closest('.tab'); if (!t) return; if (e.target.closest('.x')) close(t._t); else select(t._t); };
bar.onauxclick = (e) => { const t = e.target.closest('.tab'); if (t && e.button === 1) close(t._t); };
bar.onkeydown = (e) => { const t = e.target.closest('.tab'); if (!t) return; const n = e.key === 'ArrowRight' ? t.nextElementSibling : e.key === 'ArrowLeft' ? t.previousElementSibling : null; if (n) n.focus(); else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(t._t); } else if (e.key === 'Delete') close(t._t); };
bar.oncontextmenu = (e) => { const t = e.target.closest('.tab'); if (!t) return; e.preventDefault(); const T = t._t, others = tabs.filter((x) => x !== T && x.key !== 'home'); menu([['Load again', () => T.w && T.w.reload()], ['Open in the browser', () => E.browser(T.path)], ...(T.key === 'home' ? [] : [['Close', () => close(T)]]), ...(others.length ? [['Close the others', async () => { for (const x of others) await close(x); }]] : []), ...(shut.length ? [['Open the last closed one', back]] : [])], e.clientX, e.clientY); };
let drag = null; bar.ondragstart = (e) => { drag = e.target.closest('.tab'); drag.classList.add('drag'); }; bar.ondragover = (e) => { e.preventDefault(); const t = e.target.closest('.tab'); if (!t || !drag || t === drag || t._t.key === 'home') return; const r = t.getBoundingClientRect(); t[e.clientX < r.left + r.width / 2 ? 'before' : 'after'](drag); };
bar.ondragend = () => { if (drag) drag.classList.remove('drag'); drag = null; tabs = [...bar.children].map((c) => c._t); keep(); };
const back = () => { const o = shut.pop(); if (o) open(o); };
function menu(rows, x, y) { $('#menu')?.remove(); const m = document.createElement('div'); m.id = 'menu'; m.setAttribute('role', 'menu'); rows.forEach(([l, f]) => { const b = document.createElement('button'); b.setAttribute('role', 'menuitem'); b.textContent = l; b.onclick = () => { m.remove(); f(); }; m.append(b); }); document.body.append(m); m.style.left = Math.min(x, innerWidth - m.offsetWidth - 8) + 'px'; m.style.top = Math.min(y, innerHeight - m.offsetHeight - 8) + 'px'; $('button', m).focus(); }
addEventListener('pointerdown', (e) => { if (!e.target.closest('#menu')) $('#menu')?.remove(); if (!e.target.closest('#pop,#bar button')) pop(); }); addEventListener('blur', () => $('#menu')?.remove()); addEventListener('keydown', (e) => { if (e.key === 'Escape') { $('#menu')?.remove(); pop(); } });

// ------------------------------------------------------------------ what opens from the strip
let who = null; function pop(btn, html, small, right) {
  const p = $('#pop'); if (who) who.setAttribute('aria-expanded', 'false'); if (!btn || !btn.getBoundingClientRect || (who === btn && !p.hidden)) { p.hidden = true; who = null; return false; }
  who = btn; btn.setAttribute('aria-expanded', 'true'); p.className = small ? 's' : ''; p.innerHTML = html; p.hidden = false; const r = btn.getBoundingClientRect(); p.style.left = Math.max(8, Math.min(right ? r.right - p.offsetWidth : r.left - 60, innerWidth - p.offsetWidth - 8)) + 'px'; return true;
}
const ITEM = (u) => { const m = /^\/files\/(?:office\/(doc|sheet|slides|design)|apps\/view|planner|forms|meetings)\/([0-9a-f-]{36}|local-[0-9a-f-]{36})\//.exec(u); return m ? (/planner/.test(u) ? 'plan:' : /\/meetings\//.test(u) ? 'meeting:' : /\/forms\//.test(u) ? 'form:' : 'file:') + m[2] : ''; };
const goTo = (x) => { pop(); const k = ITEM(x.url); open({ key: k || `app:${x.url}`, app: x.icon || x.key, name: x.name, path: x.url }); };
async function launch() {
  if (!S.in || !pop($('#plus'), `<input id="pq" placeholder="Open an app or a file" aria-label="Open an app or a file" spellcheck="false"><div class="g"></div><div class="m"></div>`)) return;
  const q = $('#pq'); q.focus(); const D = await E.data() || { apps: [], recent: [] }; if (!q.isConnected) return; let on = 0, rows = [];
  const draw = () => { const t = q.value.trim().toLowerCase(), f = D.recent.filter((x) => x.name.toLowerCase().includes(t)).slice(0, t ? 9 : 5), a = D.apps.filter((x) => (f.length ? x.name : x.name + ' ' + x.line).toLowerCase().includes(t)); rows = [...a, ...f]; on = Math.min(on, Math.max(0, rows.length - 1));
    $('#pop .g').innerHTML = a.map((x, i) => `<button data-i="${i}" class="${x.off ? 'off' : ''}${t && i === on ? ' on' : ''}" title="${x.off ? 'Needs the box' : esc(x.line)}">${img(x.key)}${esc(x.name)}</button>`).join(''); $('#pop .m').innerHTML = f.map((x, i) => `<button data-i="${a.length + i}" class="${t && a.length + i === on ? 'on' : ''}">${img(x.icon)}<b>${esc(x.name)}</b><small>${esc(x.where)}</small></button>`).join(''); };
  q.oninput = () => { on = 0; draw(); }; q.onkeydown = (e) => { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); on = (on + (e.key === 'ArrowDown' ? 1 : -1) + rows.length) % (rows.length || 1); draw(); } else if (e.key === 'Enter' && rows[on]) goTo(rows[on]); };
  $('#pop').onclick = (e) => { const b = e.target.closest('[data-i]'); if (b) goTo(rows[+b.dataset.i]); }; draw();
}
$('#plus').onclick = launch;
const short = (n) => (String(n || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => [...w][0]).join('') || '?').toUpperCase(), ago = (t) => { const m = Math.round((Date.now() - t) / 6e4); return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : new Date(t).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' }); };
const rowsOf = (acts) => `<div class="m sep">${acts.map(([l], i) => `<button data-a="${i}"><b>${esc(l)}</b></button>`).join('')}</div>`, wire = (acts) => { $('#pop').onclick = (e) => { const b = e.target.closest('[data-a]'); if (b) { pop(); acts[+b.dataset.a][1](); } }; };
$('#me').onclick = () => {
  const acts = [['Settings', settings], ['Open the box in the browser', () => E.browser('/')], ['Another box', async () => { if (await E.switch()) wipe(); }], ['Sign out', leave]];
  if (pop($('#me'), `<div class="who"><span>${esc(short(S.name))}</span><div><b>${esc(S.name)}</b><small>${esc(S.box.name)}</small></div></div>${rowsOf(acts)}`, true, true)) wire(acts);
};
$('#link').onclick = () => {
  const s = S.sync, n = s ? s.problems : [], T = { near: ['On your box', 'You work on the box itself, on this network.'], away: ['Away, through TapTap', 'Your box answers over the internet. Everything works as at the desk, a little slower.'], off: ['Without the box', s ? 'It does not answer now. Go on working: your changes are kept on this computer, and go to the box when it is back.' : 'It does not answer now, and no files are kept on this computer.'] }[S.link] || ['One moment', 'I am looking for your box.'];
  const line = !s ? '' : s.busy && s.todo && (s.todo.up + s.todo.down) > 0 ? `${s.todo.up + s.todo.down} files to go.` : s.waits ? `${s.waits} change${s.waits === 1 ? '' : 's'} wait${s.waits === 1 ? 's' : ''} for the box.` : s.at ? `Everything is the same on both sides, ${ago(s.at)}.` : '';
  const acts = [['Look now', () => E.sync()], ...(s ? [['Show my files on this computer', () => E.folder({ open: true })]] : S.in && S.link !== 'off' ? [['Keep my files on this computer', () => keepAsk()]] : []), ...(S.shut ? [['Ask the box for a new key', () => E.knock()]] : []), ...(S.other ? [['I installed the box again', () => again(S.box)]] : [])];
  if (pop($('#link'), `<h3>${T[0]}</h3><p>${T[1]}${S.other ? ' Another certificate answers at its address: if you did not install the box again, somebody may be pretending to be it.' : ''}${S.shut ? ' The key of this computer has ended. Ask for a new one, or sign in once at the box.' : ''}</p>${line || (s && s.err) ? `<p>${esc((s && s.err) || line)}</p>` : ''}${n.length ? `<div class="pr">${n.map(([f, w]) => `<div><b>${esc(f.split('/').pop() || 'Your files')}</b>${esc(w)}</div>`).join('')}</div>` : ''}${rowsOf(acts)}`, true, true)) wire(acts);
};

// ------------------------------------------------------------------ questions
const size = (b) => { const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (b >= 1024 && i < 4) { b /= 1024; i++; } return `${i && b < 10 ? b.toFixed(1) : Math.round(b)} ${u[i]}`; };
const say = (html, acts) => new Promise((done) => { const d = $('#ask'); d.innerHTML = html + `<div class="acts">${acts.map(([l, , c], i) => `<button data-b="${i}" class="${c || 'soft'}">${esc(l)}</button>`).join('')}</div>`; d.oncancel = () => done(null); d.onclick = (e) => { const b = e.target.closest('[data-b]'); if (b) { d.close(); done(acts[+b.dataset.b][1]); } }; if (!d.open) d.showModal(); });
let asked = ''; async function keepAsk() {
  let i; try { i = await E.keep({ info: true }); } catch (e) { return toast(fail(e)); } let root = i.root;
  for (;;) {
    const r = await say(`<h2>Keep your files on this computer?</h2><p>Then you can go on working when the box or the internet is away. What you change goes to the box by itself when it is back, and what others change comes here.</p><div class="f"><code>${esc(root)}</code><p>${i.files} files, ${size(i.size)}. This computer has ${size(i.free)} free. Anybody who can use this account of the computer can open them.</p></div>`, [['Another folder', 'dir'], ['Not on this computer', 'no'], ['Keep them here', 'yes', 'go']]);
    if (r === 'dir') { root = (await E.folder()) || root; continue; } if (r) try { await E.keep(r === 'yes' ? { yes: true, root } : { yes: false }); if (r === 'yes') toast('Your files are on their way to this computer.'); } catch (e) { toast(fail(e)); } return;
  }
}
async function leave() {
  const n = S.sync ? S.sync.waits : 0, keepHere = S.keep && S.root;
  const r = await say(`<h2>Sign out?</h2><p>${n ? `${n} change${n === 1 ? '' : 's'} did not go to the box yet. They stay on this computer until you sign in again.` : 'You type your password the next time.'}${keepHere ? ` Your files stay in ${esc(S.root)}, unless you remove them.` : ''}</p>`, [['Stay', null], ...(keepHere && !n ? [['Sign out and remove the files here', 'remove']] : []), ['Sign out', 'yes', 'go']]);
  if (!r) return; pop(); await E.signout({ remove: r === 'remove' }); wipe(); sat = ''; render();
}
async function settings() {
  const o = await E.settings(), s = S.sync, a = S.away, d = $('#ask'), GB = 1024 ** 3;
  say(`<h2>Settings</h2><div class="f"><h4>Files on this computer</h4>${s ? `<p>Kept the same as in the box. Deleted files go to the recycle bin on the other side.</p><code>${esc(S.root)}</code><button class="soft" data-s="show">Show</button> <button class="soft" data-s="move">Another folder</button> <button class="soft" data-s="stop">Stop keeping files here</button>${s.spaces.length > 1 ? `<div style="margin-top:12px">${s.spaces.map((x) => `<label><input type="checkbox" data-sp="${esc(x.id)}"${x.on ? ' checked' : ''}${x.team ? '' : ' disabled'}>${esc(x.name)}</label>`).join('')}</div>` : ''}<label>Leave out files larger than <select data-s="max">${[.1, .5, 1, 5, 20].map((g) => `<option value="${g * GB}"${Math.abs(g * GB - s.max) < 9e6 ? ' selected' : ''}>${g < 1 ? g * 1000 + ' MB' : g + ' GB'}</option>`).join('')}</select></label>` : `<p>Without them the apps open only while the box answers.</p><button class="soft" data-s="keep">Keep my files here</button>`}</div>
    <div class="f"><h4>Away from the box</h4><p>${a.url ? `Ready. Away from this network the app comes in at ${esc(a.url.replace('https://', ''))} by itself. This computer has a key of its own until ${new Date(a.until).toLocaleDateString([], { day: 'numeric', month: 'long' })}, renewed at the box.` : a.why === 'admins' ? 'The owner lets only admins come in from outside.' : 'The box is closed from outside. An admin opens it at the box: System, Open from anywhere. Then this app finds the way by itself.'}</p></div>
    <div class="f"><label><input type="checkbox" data-s="start"${o.starts ? ' checked' : ''}>Start with the computer</label><p style="margin:8px 0 0">EHS Business Apps ${esc(o.version)}</p></div>`, [['Done', null, 'go']]);
  d.onchange = async (e) => { const t = e.target; try { if (t.dataset.s === 'start') await E.settings({ starts: t.checked }); else if (t.dataset.s === 'max') await E.keep({ max: +t.value }); else if (t.dataset.sp) await E.keep({ off: [...d.querySelectorAll('[data-sp]')].filter((x) => !x.checked).map((x) => x.dataset.sp) }); } catch (x) { toast(fail(x)); } };
  d.querySelectorAll('button[data-s]').forEach((b) => (b.onclick = async () => { const k = b.dataset.s; if (k === 'show') return E.folder({ open: true }); if (k === 'keep') { d.close(); return keepAsk(); } if (k === 'move') { const f = await E.folder(); if (f) try { await E.keep({ yes: true, root: f }); d.close(); toast('Your files go to the new folder. The old one stays as it is.'); } catch (x) { toast(fail(x)); } return; } if (k === 'stop') { await E.keep({ yes: false }); d.close(); toast('Files are no longer kept the same here. The folder stays as it is.'); } }));
}

// ------------------------------------------------------------------ the first screen: which box
const near = new Map(); let known = [];
$('#fan').innerHTML = ['docs', 'sheets', 'slides', 'files', 'planner', 'chat', 'pdf', 'studio', 'sign', 'forms', 'flows', 'business'].map((k, i) => `<img src="icons/${k}.svg" alt="" style="--n:${i}">`).join('');
function boxes() {
  const l = [...near.values()].map((w) => { const b = known.find((x) => (x.aid && w.aid ? x.aid === w.aid : x.host === w.from)); return { id: b && b.id, host: w.from, name: w.name || w.hostname || w.from, t: w.fresh ? 'New. Set it up in the browser first' : b ? (b.in ? 'You are signed in' : 'You know this one') : w.from, fresh: w.fresh }; });
  known.filter((b) => !l.some((x) => x.id === b.id)).forEach((b) => l.push({ id: b.id, host: b.host, name: b.name, t: b.in ? 'Not on this network. Open it anyway' : 'Not on this network' }));
  $('#boxes').innerHTML = l.map((x, i) => `<button class="box" data-i="${i}">${img('home')}<span><b>${esc(x.name)}</b><small>${esc(x.t)}</small></span></button>`).join(''); $('#boxes')._l = l; $('#fh').textContent = l.length > 1 ? 'Choose your box' : l.length ? 'Here it is' : 'Looking for your box'; $('#fs').textContent = l.length ? 'Press it, and sign in with your name.' : 'On the same network it comes by itself. From far away, type its TapTap address.';
}
$('#boxes').onclick = (e) => { const b = e.target.closest('.box'); if (b) enter($('#boxes')._l[+b.dataset.i], b); }; $('#addr').onsubmit = (e) => { e.preventDefault(); const h = $('#host').value.trim(); if (h) enter({ host: h }, $('#addr button')); };
async function enter(x, b) { if (x.fresh) return toast('Open this box in the browser first, and finish its first steps.'); b.classList.add('busy'); b.disabled = true; try { let r = await E.open({ id: x.id || '', host: x.host }); if (r.changed) await again(r); } catch (e) { toast(fail(e), [], true); } b.classList.remove('busy'); b.disabled = false; }
const again = async (r) => { if ((await say(`<h2>Is this really ${esc(r.name)}?</h2><p>Another certificate answers at ${esc(r.host)} than before. If you installed the box again, that is normal. If not, do not type your password there.</p>`, [['I installed it again', 1, 'go red'], ['Do not open', 0]])) === 1) try { wipe(); sat = ''; await E.again({ id: r.id, host: r.host }); } catch (e) { toast(fail(e)); } };
E.onBox((w) => { near.set(w.key, w); if (!S.box) boxes(); });

// ------------------------------------------------------------------ the state, told by the main process
async function render() {
  const find = !S.box, ready = !!(S.box && S.link); document.body.classList.toggle('find', find); document.body.classList.toggle('out', !S.in);
  if (find) { sat = ''; known = await E.known(); boxes(); return; }
  const l = $('#link'), s = S.sync, bad = s && (s.problems.length || s.err); l.className = `${S.joining ? 'join' : S.link || 'join'}${s && s.busy && s.todo ? ' busy' : ''}${bad && S.link !== 'off' ? ' bad' : ''}`;
  $('span', l).textContent = S.joining ? 'Bringing it together' : S.link === 'off' ? (s && s.waits ? `Without the box, ${s.waits} waiting` : 'Without the box') : bad ? 'Look here' : s && s.busy && s.todo && s.todo.up + s.todo.down > 2 ? `${s.todo.up + s.todo.down} files to go` : S.link === 'away' ? 'Away' : S.link === 'near' ? S.box.name : 'One moment';
  l.title = S.link === 'off' ? 'Your changes are kept on this computer' : ''; $('#me').textContent = short(S.name); if (!ready) return;
  const me = `${S.box.id}:${S.in ? S.user : ''}`;
  if (sat !== me) {
    const was = sat, first = tabs[0] && was.split(':')[0] === S.box.id ? tabs[0] : null; sat = me;
    if (!first) { wipe(); add({ key: 'home', app: 'home', name: 'Home', path: HOME }); select(tabs[0]); } else if (!S.in) { tabs.slice(1).forEach((t) => { t.el.remove(); t.v.remove(); }); tabs = [first]; if (!/^\/login\//.test(first.path)) first.w ? first.w.loadURL(S.box.base + HOME).catch(() => {}) : 0; select(first); }
    if (S.in) { const t = await E.tabs(); if (sat !== me) return; if (t && tabs.length === 1) { t.rows.forEach((o) => add(o)); if (tabs[t.at]) select(tabs[t.at]); } if (S.keep === undefined && S.link !== 'off' && asked !== me) { asked = me; setTimeout(keepAsk, 900); } E.ready(); }
  }
}
E.onState((s) => { const door = s.door && !S.door; S = s; render(); if (door && tabs[0] && tabs[0].w) { select(tabs[0]); tabs[0].w.loadURL(S.box.base + '/outside/door/?next=' + encodeURIComponent(HOME)).catch(() => {}); } }); E.onTab(open); E.onToast((t) => toast(t.text, [], t.long)); E.onDone((d) => toast(`${d.name} is in Downloads.`, [['Open', () => E.show({ path: d.path, open: true })], ['Show', () => E.show({ path: d.path })]]));
E.onEmpty((id) => close(tabs.find((t) => t.id === id), true)); E.onGo((u) => open({ key: ITEM(u) || `page:${u}`, app: { doc: 'docs', sheet: 'sheets', slides: 'slides', design: 'studio' }[(u.match(/office\/(\w+)/) || [])[1]] || 'file', path: u }));
E.onKey((k) => { if (!S.in) return; const i = tabs.indexOf(at), n = tabs.length; if (k === 'new') launch(); else if (k === 'close') close(at); else if (k === 'back') back(); else if (k === 'next' || k === 'before') select(tabs[(i + (k === 'next' ? 1 : -1) + n) % n]); else if (k[0] === 'n') select(k === 'n9' ? tabs[n - 1] : tabs[+k[1] - 1]); });
(async () => { (await E.near()).forEach((w) => near.set(w.key, w)); S = await E.state(); render(); if (!S.box) E.look(); })();
