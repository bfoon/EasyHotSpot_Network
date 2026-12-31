'use strict';
/* The window: the boxes nearby, the ones you opened on the left, and one page for each. A box closes when you sign out. */
const $ = (s, r = document) => r.querySelector(s), esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const E = window.ehs, near = new Map(), tabs = new Map(); let known = [], at = '', searching = true, began = Date.now();
const COLORS = ['#2fd27d', '#38bdf8', '#ff9f5a', '#c084fc', '#facc15', '#f472b6', '#5eead4', '#7c9cff', '#a3e635', '#fb7185'], color = (t) => COLORS[[...String(t)].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % COLORS.length];
const short = (n) => { const w = String(n || '?').replace(/[^\p{L}\p{N} ]/gu, '').split(/\s+/).filter(Boolean); return ((w[0] || '?')[0] + (w[1] ? w[1][0] : (w[0] || '')[1] || '')).toUpperCase(); };
const fail = (e) => String((e && e.message) || e).replace(/^Error invoking remote method '[^']+': (\w*Error: )?/, '');
let fur = null; try { fur = new window.EasyFur($('#easy'), { fur: 'mint', shape: 'fluffy', wear: 'none', size: .6 }); fur.start(); fur.mood('listen'); } catch { /* without him it works too */ }
addEventListener('pointermove', (e) => fur && fur.look && at === '' && fur.look(e.clientX, e.clientY), { passive: true });
let tt = 0; const toast = (t) => { const x = $('#toast'); x.textContent = t; x.classList.add('on'); clearTimeout(tt); tt = setTimeout(() => x.classList.remove('on'), 3800); };

// ------------------------------------------------------------------ the boxes nearby
const same = (b, w) => (b.aid && w.aid ? b.aid === w.aid : b.host === w.from);
function draw() {
  const rows = [...near.values()].map((w) => ({ w, b: known.find((b) => same(b, w)) })), gone = known.filter((b) => !b.open && ![...near.values()].some((w) => same(b, w)));
  const list = [...rows.map(({ w, b }) => ({ k: b ? b.id : w.key, id: b && b.id, host: w.from, name: w.name || w.hostname || w.from, s: w.fresh ? 'fresh' : b && b.open ? 'open' : '', t: w.fresh ? 'New: set it up' : b && b.open ? 'Open' : b ? 'Sign in again' : 'Press to open' })),
    ...known.filter((b) => b.open && ![...near.values()].some((w) => same(b, w))).map((b) => ({ k: b.id, id: b.id, host: b.host, name: b.name, s: 'open', t: 'Open' })), ...gone.map((b) => ({ k: b.id, id: b.id, host: b.host, name: b.name, s: b.online ? '' : 'gone', t: b.online ? 'Sign in again' : 'Does not answer now' }))]
    .sort((a, b) => (b.s === 'fresh') - (a.s === 'fresh') || (a.s === 'gone') - (b.s === 'gone') || a.name.localeCompare(b.name));
  const el = $('#boxes'), was = new Map([...el.children].map((c) => [c.dataset.k, c]));
  list.forEach((x) => { let c = was.get(x.k); was.delete(x.k); if (!c) { c = document.createElement('button'); c.dataset.k = x.k; } const busy = c.classList.contains('busy'); c.className = `box ${x.s}${busy ? ' busy' : ''}`; c.style.setProperty('--k', color(x.name)); c._x = x; const h = `<span class="art"><span class="front"><i></i><i></i><i></i><s></s></span></span><b>${esc(x.name)}</b><small>${esc(x.host)}</small><em>${busy ? 'Opening…' : esc(x.t)}</em>`; if (c._h !== h) c.innerHTML = c._h = h; el.append(c); });
  was.forEach((c) => c.remove());
  const n = list.filter((x) => x.s !== 'gone').length, fresh = [...near.values()].some((w) => w.fresh); document.body.classList.toggle('calm', n > 0);
  $('#head').textContent = fresh ? 'A new box is here!' : n > 1 ? `I found ${n} boxes` : n ? 'There it is!' : searching ? 'I am looking for your boxes' : 'I cannot see a box yet';
  $('#sub').textContent = fresh ? 'Press it, and we set it up together.' : n ? 'Press one. It stays open until you sign out.' : searching ? 'Stay on the same network as the box.' : 'Is it on, and is this computer on its network? From far away, press Somewhere else and type its TapTap address.';
}
E.onBox((w) => { const first = !near.has(w.key); near.set(w.key, w); if (first && fur && !at) { fur.mood('happy'); fur.act('hop'); } draw(); });
$('#boxes').onclick = (e) => { const c = e.target.closest('.box'); if (c) go(c._x, c); };
$('#boxes').oncontextmenu = (e) => { const c = e.target.closest('.box'); if (c && c._x.id) { e.preventDefault(); c._x.s === 'open' ? tabMenu(c._x.id, e.clientX, e.clientY) : menu(c._x.name, [['Forget this box', async () => { await E.forget(c._x.id); await load(); }]], e.clientX, e.clientY); } };
async function look() { searching = true; began = Date.now(); if (fur) fur.mood('listen'); draw(); await E.look().catch(() => {}); await new Promise((r) => setTimeout(r, Math.max(0, 4000 - (Date.now() - began)))); searching = false; draw(); if (!near.size && fur) fur.mood('worried'); }
$('#again').onclick = look; $('#else').onclick = () => { $('#addr').hidden = false; $('#else').hidden = true; $('#host').focus(); };
$('#addr').onsubmit = async (e) => { e.preventDefault(); const h = $('#host').value.trim(); if (!h) return; if (!/[/]|\d\s*-\s*\d/.test(h.replace(/^https?:\/\//, ''))) return go({ host: h, name: h }); const b = $('#addr .go'); b.disabled = true; try { const n = await E.sweep(h); toast(n ? `${n} found` : 'Nobody answered there.'); } catch (x) { toast(fail(x)); } b.disabled = false; b.textContent = 'Open'; };
E.onSweep(({ d, t }) => { $('#addr .go').textContent = d < t ? `${d} of ${t}` : 'Open'; });

// ------------------------------------------------------------------ open one
const load = async () => { known = await E.known(); draw(); paint(); };
async function go(x, card) {
  if (x.id && tabs.has(x.id)) return select(x.id); if (card) { card.classList.add('busy'); draw(); }
  try { let r = await E.open({ id: x.id || '', host: x.host }); if (r.changed) r = await other(r); if (r) { await load(); show(r.box, true); select(r.box.id); } } catch (e) { toast(fail(e)); if (fur) { fur.mood('worried'); fur.act('shake'); } }
  if (card) { card.classList.remove('busy'); draw(); }
}
const say = (h, t, acts) => new Promise((done) => { const d = $('#ask'); $('h2', d).textContent = h; $('p', d).textContent = t; const a = $('.acts', d); a.innerHTML = ''; acts.forEach(([l, v, c]) => { const b = document.createElement('button'); b.className = c || 'soft'; b.textContent = l; b.onclick = () => { d.close(); done(v); }; a.append(b); }); d.oncancel = () => done(null); d.showModal(); });
const other = async (r) => ((await say(`Is this really ${r.name}?`, `Another certificate answers at ${r.host} than before. If you installed the box again, that is normal. If not, somebody may be pretending to be your box: do not type your password there.`, [['I installed it again', 1, 'go bad'], ['Do not open', 0, 'go']])) ? E.again({ id: r.id, host: r.host }).then((a) => { if (a.changed) throw new Error('What the box announces and what answers do not fit together. I do not open it.'); return a; }) : null);

function show(b, fresh) {
  if (tabs.has(b.id)) return; const t = document.createElement('button'), v = document.createElement('div'), T = { b, t, v, w: null, inside: false, bad: false, retry: 0 }; tabs.set(b.id, T);
  t.className = `tab${fresh ? ' new' : ''}`; t.dataset.id = b.id; t.setAttribute('role', 'tab'); t.draggable = true; $('#open').append(t); v.className = 'v'; v.style.setProperty('--k', color(b.name)); v.innerHTML = `<div class="wait"><div class="bars"><i></i><i></i><i></i></div><b>${esc(b.name)}</b><p>One moment</p></div>`;
  $('#views').append(v); page(T); paint();
}
function page(T) {
  const { v } = T, w = T.w = document.createElement('webview'); w.setAttribute('partition', T.b.partition); w.setAttribute('allowpopups', ''); w.setAttribute('src', T.b.base + '/'); v.append(w);
  w.addEventListener('did-navigate', (e) => { const u = new URL(e.url); if (e.httpResponseCode >= 502) return away(T); clear(T); if (u.pathname === '/login/' && !u.search && T.inside) return left(T.b.id, true); if (!/^\/(login|welcome|logout)\//.test(u.pathname) && u.origin === T.b.base && !u.pathname.startsWith('/outside/')) T.inside = true; if (u.pathname === '/login/') E.watch(); });
  w.addEventListener('dom-ready', async () => {
    // a page process that started without the browser's own styles (its files were not all there yet) shows a jumble: a fresh page takes its place, once
    const ok = await w.executeJavaScript('getComputedStyle(document.head).display==="none"').catch(() => true); if (!ok && !T.healed) { T.healed = true; w.remove(); return setTimeout(() => tabs.get(T.b.id) === T && page(T), 500); } if (!ok) toast('This page looks wrong. Close me completely, and open me again.');
    $('.wait', v)?.remove();
  });
  w.addEventListener('did-fail-load', (e) => { if (e.isMainFrame && e.errorCode !== -3) away(T); });
  w.addEventListener('page-title-updated', (e) => { T.title = e.title; paint(); });
}
// the box does not answer: say so, and try again until it does
function away(T) {
  T.bad = true; $('.wait', T.v)?.remove(); if (!$('.away', T.v)) { const d = document.createElement('div'); d.className = 'away'; d.innerHTML = `<div class="moon"></div><h1>${esc(T.b.name)} does not answer</h1><p>Is it on? Is this computer still on its network? I look again every few seconds, and open it where you were.</p><button class="soft">Try now</button>`; $('button', d).onclick = () => again(T); T.v.append(d); }
  clearTimeout(T.retry); T.retry = setTimeout(() => again(T), 6000); paint();
}
const again = (T) => { if (T.bad && tabs.has(T.b.id)) { const u = T.w.getURL(); T.w.loadURL(u.startsWith(T.b.base) ? u : T.b.base + '/').catch(() => {}); } };
const clear = (T) => { T.bad = false; clearTimeout(T.retry); $('.away', T.v)?.remove(); paint(); };
E.onMoved((b) => { const T = tabs.get(b.id); const k = known.findIndex((x) => x.id === b.id); if (k >= 0) known[k] = b; if (!T) return; const u = T.w.getURL(), old = T.b.base, was = T.b.line; T.b = b; T.bad = true; T.w.loadURL(b.base + (u.startsWith(old) ? u.slice(old.length) : '/')).catch(() => {}); toast(b.line === 'away' ? `${b.name}: you are away now. I go through TapTap.` : was === 'away' ? `${b.name}: you are on its network again.` : `${b.name} has a new address. I followed it.`); });

async function left(id, self) {                                                        // signed out: only this closes a box
  const T = tabs.get(id); if (!T) return; const name = T.b.name; clearTimeout(T.retry);
  if (!self && !T.bad) await Promise.race([T.w.executeJavaScript(`fetch("/logout/",{method:"POST",credentials:"same-origin",headers:{"X-CSRFToken":(document.querySelector("[name=csrfmiddlewaretoken]")||{}).value||(document.cookie.match(/csrftoken=([^;]+)/)||[])[1]||""}}).then(r=>r.status)`).catch(() => {}), new Promise((r) => setTimeout(r, 3000))]);
  await E.shut(id); T.t.remove(); T.v.remove(); tabs.delete(id); await load(); toast(`Signed out of ${name}.`); if (at === id) { const next = [...tabs.keys()].pop(); next ? select(next) : home(); }
}

// ------------------------------------------------------------------ the left side
function paint() { for (const [id, T] of tabs) { const b = known.find((x) => x.id === id) || T.b; T.t.style.setProperty('--k', color(b.name)); T.t.classList.toggle('on', id === at); T.t.classList.toggle('up', !T.bad && b.online !== false); T.t.classList.toggle('down', T.bad || b.online === false); T.t.setAttribute('aria-selected', id === at); T.t.classList.toggle('away', b.line === 'away'); T.t.title = `${b.name}\n${b.line === 'away' ? 'Away, through TapTap' : b.host}${T.bad ? '\nDoes not answer' : ''}`; const h = `${esc(short(b.name))}<u></u>`; if (T.t._h !== h) T.t.innerHTML = T.t._h = h; } document.title = at && tabs.has(at) ? `${tabs.get(at).b.name} · EHS Connect` : 'EHS Connect'; }
function select(id) { const T = tabs.get(id); if (!T) return; at = id; document.body.classList.add('in'); for (const [k, x] of tabs) x.v.classList.toggle('on', k === id); if (fur) fur.stop(); paint(); E.settings({ last: id }); T.w.focus(); }
function home() { at = ''; document.body.classList.remove('in'); for (const x of tabs.values()) x.v.classList.remove('on'); if (fur) { fur.start(); fur.mood('happy'); } paint(); draw(); }
$('#home').onclick = $('#plus').onclick = home; $('#open').onclick = (e) => { const t = e.target.closest('.tab'); if (t) select(t.dataset.id); };
$('#open').oncontextmenu = (e) => { const t = e.target.closest('.tab'); if (t) { e.preventDefault(); tabMenu(t.dataset.id, e.clientX, e.clientY); } };
const tabMenu = (id, x, y) => { const T = tabs.get(id); if (T) menu(T.b.name, [['Load again', () => T.bad ? again(T) : T.w.reload()], ['Open in the browser', () => E.browser(id)], ['Sign out and close', () => left(id)]], x, y); };
function menu(head, rows, x, y) { const m = $('#menu'); m.innerHTML = `<b>${esc(head)}</b>`; rows.forEach(([l, f]) => { const b = document.createElement('button'); b.setAttribute('role', 'menuitem'); b.textContent = l; b.onclick = () => { m.hidden = true; f(); }; m.append(b); }); m.hidden = false; m.style.left = Math.min(x, innerWidth - m.offsetWidth - 8) + 'px'; m.style.top = Math.min(y, innerHeight - m.offsetHeight - 8) + 'px'; $('button', m).focus(); }
addEventListener('pointerdown', (e) => { if (!e.target.closest('#menu')) $('#menu').hidden = true; }); addEventListener('blur', () => { $('#menu').hidden = true; }); addEventListener('keydown', (e) => { if (e.key === 'Escape') $('#menu').hidden = true; });
let drag = null; $('#open').ondragstart = (e) => { drag = e.target.closest('.tab'); drag.classList.add('drag'); }; $('#open').ondragover = (e) => { e.preventDefault(); const t = e.target.closest('.tab'); if (!t || !drag || t === drag) return; const r = t.getBoundingClientRect(); t[e.clientY < r.top + r.height / 2 ? 'before' : 'after'](drag); }; $('#open').ondragend = () => { drag?.classList.remove('drag'); drag = null; E.order([...$('#open').children].map((x) => x.dataset.id)); };
E.onKey((k) => { const ids = [...$('#open').children].map((x) => x.dataset.id); if (k === 'find') return home(); if (k[0] === 'n' && k.length === 2) return ids[k[1] - 1] && select(ids[k[1] - 1]); if (ids.length) select(ids[(ids.indexOf(at) + (k === 'before' ? -1 : 1) + ids.length) % ids.length]); });
E.onUp((m) => { for (const b of known) if (b.id in m) { const back = b.online === false && m[b.id].online, T = tabs.get(b.id); b.online = m[b.id].online; b.name = m[b.id].name; b.line = m[b.id].line; if (T) T.b.name = b.name; if (back && tabs.get(b.id)?.bad) again(tabs.get(b.id)); } paint(); if (!at) draw(); });
$('#gear').onclick = async () => { const s = await E.settings(); $('#sStart').checked = s.starts; $('#sTell').checked = s.tell !== false; $('#ver').textContent = `EHS Connect ${s.version}`; $('#set').showModal(); };
$('#setX').onclick = () => $('#set').close(); $('#sStart').onchange = (e) => E.settings({ starts: e.target.checked }); $('#sTell').onchange = (e) => E.settings({ tell: e.target.checked });

// ------------------------------------------------------------------ start: everything that was open is open again
(async () => { (await E.near()).forEach((w) => near.set(w.key, w)); await load(); const s = await E.settings(), open = known.filter((b) => b.open); open.forEach((b) => show(b)); if (open.length) select(tabs.has(s.last) ? s.last : open[0].id); look(); })();
