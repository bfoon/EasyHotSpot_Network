// EasyCode — the main process: one box, a tab for each project, the projects on this computer, and the way to the box from far away.
//
//   near   the box answers on this network            the editor comes from the box
//   away   it answers through TapTap                  the same editor, at the box's address there, with this computer's own key
//   off    it does not answer                         the same addresses, answered from the project's folder (local.js), and sent on later (folder.js)
'use strict';
const { app, BrowserWindow, ipcMain, shell, Menu, session, screen, dialog, powerMonitor, webContents, nativeTheme, net } = require('electron');
const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const { Discovery, hello } = require('./discovery');
const { meet, fpOf } = require('./boxapi');
const { Store } = require('./store');
const { Steady, isHard, nets } = require('./steady');
const { Folder, Offline, MARK } = require('./folder');
const { Wire } = require('./wire');
const { Kit } = require('./kit');
const { Local } = require('./local');
const { what, decide } = require('./route');
const term = require('./term');

if (process.env.EHS_CODE_DATA) app.setPath('userData', process.env.EHS_CODE_DATA);
if (!app.requestSingleInstanceLock()) app.quit();
app.setAppUserModelId('gm.easysolutions.easycode');
nativeTheme.themeSource = 'dark';

let win = null, store = null, D = null, quitting = false;
const disc = new Discovery(), rooms = new Map(), gave = new Set(), ICON = path.join(__dirname, '..', 'renderer', 'icon.png'), PC = os.hostname().replace(/[^\p{L}\p{N} .-]/gu, '').slice(0, 24) || 'computer', NAME = /^[a-z0-9][a-z0-9._-]{0,59}$/;
const send = (ch, d) => { if (win && !win.isDestroyed()) win.webContents.send(ch, d); }, toast = (text, long) => send('toast', { text, long }), wait = (ms) => new Promise((ok) => setTimeout(ok, ms));
const origin = (url) => { try { return new URL(url).origin; } catch { return ''; } }, part = (b) => `persist:ehsc-${b.id.replace(/[^A-Za-z0-9_.-]/g, '_')}`, lan = (b) => `${b.scheme || 'https'}://${b.host}`, bases = (b) => [lan(b), ...(b.away && b.away.url ? [origin(b.away.url)] : [])];
const pages = () => (D ? webContents.getAllWebContents().filter((w) => !w.isDestroyed() && w.getType() === 'webview' && w.session === D.ses) : []), ask = (wc, js, ms = 2500) => Promise.race([wc.executeJavaScript(js, true).catch(() => null), wait(ms).then(() => null)]);
const DIRTY = '!!(window.IDE&&IDE.ed&&IDE.ed.dirty&&IDE.ed.dirty()&&(IDE.ed.saveAll(),true))';

// ------------------------------------------------------------------ the room of a box: its cookies, its certificate, who may what
const MAY = new Set(['media', 'notifications', 'fullscreen', 'clipboard-read', 'clipboard-sanitized-write', 'pointerLock']);
function room(b) {
  if (rooms.has(b.id)) return rooms.get(b.id);
  const s = session.fromPartition(part(b)), box = () => store.box(b.id) || b, own = (url) => bases(box()).includes(origin(url)); rooms.set(b.id, s);
  s.setUserAgent(`${s.getUserAgent().replace(/ (EasyCode|ehs-code|Electron)\/\S+/gi, '')} EHS-Code/${app.getVersion()}`);
  s.setPermissionRequestHandler((_w, x, done, d) => done(MAY.has(x) && own(d.requestingUrl))); s.setPermissionCheckHandler((_w, x, o) => MAY.has(x) && own(o));
  // the box signs its certificate itself: good only when it is the one it always had. TapTap's address has a public one: the usual rules
  s.setCertificateVerifyProc((q, done) => { const pin = q.hostname === box().host && !box().only ? store.pin(box().aid, box().host) : ''; done(pin ? (fpOf(q.certificate) === pin ? 0 : -2) : -3); });
  s.webRequest.onBeforeRequest((_d, done) => done({}));                       // (so that the pages' own requests can be answered from here later on)
  s.webRequest.onCompleted((d) => {
    if (!D || D.ses !== s || D.front || d.fromCache || !d.url.startsWith(D.base + '/')) return; if (d.statusCode < 500) D.steady.proof();
    const m = /^\/ide\/([^/]+)\/api\/([a-z]+)\//.exec(d.url.slice(D.base.length)); if (m && d.method === 'POST' && d.statusCode < 400 && !['ui', 'outline', 'search', 'check', 'python', 'complete', 'bring', 'put', 'quick'].includes(m[2])) soon(m[1], 1500); if (m && d.method === 'GET' && (m[2] === 'file' || m[2] === 'tree') && d.statusCode < 400) soon(m[1], 1500); if (m && m[2] === 'turn') D.busyAt.set(m[1], Date.now());
  });
  s.on('will-download', download); return s;
}

// ------------------------------------------------------------------ the desk: the box in use, this person, and the projects kept here
const where = (b, user) => path.join(app.getPath('userData'), 'boxes', b.id, crypto.createHash('sha1').update(user || '-').digest('hex').slice(0, 12));
const mine = () => (D && D.user ? (D.box.users || {})[D.user] || {} : {}), put = (rec) => { D.box = store.put({ id: D.box.id, ...rec }); }, setMine = (rec) => put({ users: { ...(D.box.users || {}), [D.user]: { ...mine(), ...rec } } });
const cookie = async (name, base) => { const [c] = await D.ses.cookies.get({ url: base + '/', name }); return c ? c.value : ''; };

function sit(b) {
  if (D) { D.gone = true; quiet(); front(false); }
  D = { box: b, ses: room(b), link: '', steady: new Steady({ nets }), user: b.in ? b.user : '', name: '', kit: { static: () => null, page: () => '', data: () => null, x: {} }, projects: new Map(), timers: new Map(), eyes: new Map(), errs: {}, busyAt: new Map(), front: false, step: '', fails: new Map() };
  D.local = new Local({ kit: D.kit }); if (D.user) settle();
}
function quiet() { if (!D) return; for (const w of D.eyes.values()) w.close(); D.eyes.clear(); for (const t of D.timers.values()) clearTimeout(t); D.timers.clear(); D.projects.clear(); if (D.wire) D.wire.cut(); }
function settle() {
  const dir = where(D.box, D.user), d = D; quiet(); d.kit = new Kit(path.join(dir, 'kit')); d.name = (d.kit.data() || { me: {} }).me.name || d.user;
  d.wire = new Wire({ net: (u, o) => d.ses.fetch(u, { ...o, bypassCustomProtocolHandlers: true, credentials: 'include' }), base: () => (d.gone ? '' : d.base || ''), token: () => cookie('ehs_csrf', d.base) });
  for (const n of mine().projects || []) take(n); d.local = new Local({ kit: d.kit, projects: d.projects, changed: (n) => { tell(); soon(n, 1500); } });
}
/** A project that is kept here. */
function take(name) {
  const d = D, f = new Folder({ name, root: path.join(mine().root, name), state: path.join(where(d.box, d.user), 'projects', name), remote: d.wire.project(name), pc: PC, trash: bin, ask: many, on: (k, x) => heard(d, name, k, x) }); d.projects.set(name, f); eye(name); return f;
}
function eye(name) { const f = D.projects.get(name); if (!f || D.eyes.has(name) || !fs.existsSync(f.root)) return; try { const w = fs.watch(f.root, { recursive: process.platform !== 'linux' }, (_e, n) => { if (!n || !/(^|[\\/])(node_modules|\.git|\.venv|__pycache__)([\\/]|$)|\.ehs-/.test(n)) { soon(name, 2500); tell(); } }); w.on('error', () => {}); D.eyes.set(name, w); } catch { /* it is looked at every minute anyway */ } }
async function bin(p) { try { await shell.trashItem(p); } catch { const to = path.join(app.getPath('userData'), 'bin', new Date().toISOString().slice(0, 10)); fs.mkdirSync(to, { recursive: true }); fs.cpSync(p, path.join(to, `${Date.now()}-${path.basename(p)}`), { recursive: true }); fs.rmSync(p, { recursive: true }); } }
async function many(side, n, name) {
  if (!win) return null; const { response } = await dialog.showMessageBox(win, { type: 'warning', title: 'Many files were deleted', message: side === 'box' ? `${n} files of ${name} are gone from this computer. Delete them in the box too?` : `${n} files of ${name} were deleted in the box. Move them to the recycle bin of this computer too?`, detail: 'If this was not on purpose, keep them.', buttons: ['Keep the files', side === 'box' ? 'Delete in the box' : 'To the recycle bin', 'Ask me later'], defaultId: 0, cancelId: 2, noLink: true }); return [false, true, null][response];
}
function heard(d, name, k, x) {
  if (d !== D) return; const b = (p) => path.posix.basename(p);
  if (k === 'merged') toast(`${b(x.path)} was changed on both sides. Both changes are in it now.`); else if (k === 'two') toast(`${b(x.path)} was changed twice in the same lines. Yours is beside it: ${b(x.copy)}.`, true); else if (k === 'note') toast(x.text, true); else if (k === 'commit') toast(`Committed in the box: ${x.message.split('\n')[0]}`); else if (k === 'again') soon(name, 400); tell();
}
/** A round for one project in a moment (and for every one now and then). */
function soon(name, ms) { const d = D; if (!d || !d.projects.has(name)) return; clearTimeout(d.timers.get(name)); d.timers.set(name, setTimeout(() => d === D && round(name), ms)); }
async function round(name) {
  const d = D, f = d && d.projects.get(name); if (!f || !d.base || (d.link === 'off' && !d.step)) return false;
  try { tell(); await f.run(); delete d.errs[name]; eye(name); if (!d.kit.page(name) || Date.now() - (f.paged || 0) > 36e5) { f.paged = Date.now(); const r = await d.wire.call(`/ide/${name}/`, { raw: true }); d.kit.setPage(name, await r.text()); } return true; } catch (e) { if (!(e instanceof Offline)) d.errs[name] = e.status === 404 ? 'This project is not in the box any more.' : e.message; if (d.wire.out) check(); return false; } finally { tell(); }
}

let told = 0; function tell() { if (!told) told = setTimeout(async () => { told = 0; send('state', await state()); }, 300); }
async function state() {
  if (!D) return { box: null }; const b = D.box, me = mine(), projects = {};
  for (const [n, f] of D.projects) projects[n] = { busy: !!f.running, todo: f.todo, at: f.at, waits: await f.waits().catch(() => 0), commits: f.s.commits.length, notes: f.s.notes.slice(-5), problems: Object.entries(f.problems).slice(0, 20), err: D.errs[n] || '', root: f.root, ready: !!D.kit.page(n) };
  return { box: { id: b.id, name: b.name, host: b.host, base: D.base || lan(b), partition: part(b) }, in: !!D.user, user: D.user, name: D.name, link: D.link, joining: D.step, keep: me.keep, root: me.root || '', other: !!D.other, shut: !!D.shut && D.link === 'off', door: !!D.knock, kit: D.kitting || '', projects, away: { url: (b.away && b.away.url) || '', why: b.why || '', until: (b.away && b.away.until) || '' } };
}

// ------------------------------------------------------------------ near, away, or off
async function reach() {
  const b = D.box, d = D; d.other = false; d.hard = !!b.only;
  if (!b.only) try { const m = await meet(b.host, { pin: store.pin(b.aid, b.host), https: b.scheme !== 'http', timeout: 8000 }); if (!b.aid || m.who.aid === b.aid) { if (m.who.name && m.who.name !== b.name) put({ name: m.who.name }); return 'near'; } } catch (e) { d.hard = isHard(e); if (e.code === 'PIN_MISMATCH') { d.other = true; d.hard = true; } }
  const n = disc.list().find((w) => w.aid && w.aid === b.aid && w.from !== b.host && Date.now() - w.seen < 40000);
  if (n && (d.hard || !d.link || d.link === 'off' || d.steady.fails >= 2) && await moved(n.from)) return 'near';          // a slow answer is no reason to go to its other address
  if (b.away && b.away.url) try {
    const r = await d.ses.fetch(b.away.url + '/api/v1/desktop/hello', { bypassCustomProtocolHandlers: true, credentials: 'include', signal: AbortSignal.timeout(9000) }); d.shut = r.status === 401; if (d.shut) return d.knock || !d.user ? 'away' : 'off';
    const w = await r.json(); if (w.app === 'easyhotspot' && (!b.aid || w.aid === b.aid)) { d.other = d.knock = false; if (!b.aid && w.aid) { if (w.fp) store.setPin(w.fp, w.aid); put({ aid: w.aid, name: w.name || b.name }); } return 'away'; }
  } catch { /* no internet, or the door is closed */ }
  return 'off';
}
/** The box has another address on this network: the same certificate must be there, then its sign-in moves along. */
async function moved(host) { const b = D.box, pin = store.pin(b.aid); if (!pin) return false; try { const m = await meet(host, { pin, timeout: 8000 }); if (m.who.aid !== b.aid) return false; const old = lan(b); store.setPin(pin, host); put({ host, scheme: 'https', only: false }); await carry(old, lan(D.box)); return true; } catch { return false; } }
async function carry(from, to) { if (from !== to) for (const c of await D.ses.cookies.get({ url: from + '/' })) if (!c.name.startsWith('__Host-')) await D.ses.cookies.set({ url: to + '/', name: c.name, value: c.value, path: '/', httpOnly: c.httpOnly, secure: to.startsWith('https'), expirationDate: c.expirationDate, sameSite: c.sameSite }).catch(() => {}); }

let looking = null;
const check = () => (looking = looking || (async () => {
  const d = D; if (!d) return; const seen = await reach(); if (d !== D) return; const next = d.steady.next(seen, d.hard);
  if (d.steady.unsure) { clearTimeout(d.soonCheck); d.soonCheck = setTimeout(() => d === D && check(), 2500); } await change(next);
})().catch((e) => console.error('check', e)).finally(() => { looking = null; }));

async function change(next) {
  const d = D, was = d.link, there = next === 'near' ? lan(d.box) : next === 'away' ? origin(d.box.away.url) : ''; if (next === was && (next === 'off' || d.base === there)) { retry(); return; }
  if (d.wire) d.wire.cut();
  if (next === 'off') { d.link = 'off'; d.base = d.base || (bases(d.box).includes(d.box.at) ? d.box.at : lan(d.box)); front(true); tell(); retry(true); return; }
  const old = d.base || d.box.at || lan(d.box); if (old !== there) await carry(old, there);
  if (was || pages().length) { if (!d.front) front(true); d.step = 'join'; d.base = there; tell(); await land(old, there); } else d.base = there;
  if (d !== D) return; front(false); d.link = next; d.step = ''; put({ at: there }); tell(); retry(true); after();
}

/** The box is there again: what was written here goes out first, while the open editors still write here. They stand on the hash of each
 *  file, which is the same on both sides, so most of them go on without a reload. */
async function land(old, base) {
  const d = D, busy = async () => { let n = false; for (const w of pages()) if (await ask(w, DIRTY)) n = true; return n; }, open = new Set(pages().map((w) => what(new URL(w.getURL() || 'http://x/').pathname).project).filter((n) => d.projects.has(n)));
  for (let i = 0, till = Date.now() + (old === base ? 25000 : 60000); Date.now() < till; i++) {
    const now = await busy(); let ok = true, left = 0; for (const n of open) { ok = await round(n) && ok; const f = d.projects.get(n); if (f) left += Math.max(0, await f.waits() - Object.keys(f.problems).length); } if (d !== D) return;
    if (ok && !left && !now && !(await busy())) break; if (!ok && i > 4 && !now) break; await wait(500);
  }
  front(false);
  for (const w of pages()) {
    const u = w.getURL(); if (!u.startsWith('http')) continue; const x = new URL(u);
    if (old !== base && await ask(w, DIRTY)) { toast(`${w.getTitle().split(' · ')[0]} still has a change that is not saved. Copy it before you close it.`, true); continue; }
    if (old !== base || await ask(w, '!!(window.EHSLOCAL||window.IDE&&IDE.B.offline)')) w.loadURL(base + x.pathname + x.search).catch(() => {}); else ask(w, 'window.IDE&&IDE.sync&&IDE.sync().then(()=>IDE.git.load()).catch(()=>{});1');
  }
}
/** Pages that failed when the line broke are asked for again. */
function retry(now) { for (const w of pages()) { const f = D.fails.get(w.id); if (f && (now || Date.now() - f.at > 4000) && D.link) { D.fails.delete(w.id); let u = f.url; const o = origin(u), to = D.base || o; if (o !== to && bases(D.box).includes(o)) u = to + u.slice(o.length); w.loadURL(u).catch(() => {}); } } }
/** Puts this computer in the place of the box, or takes it away again. */
function front(on) {
  if (!D || D.front === on) return; const s = D.ses, d = D; D.front = on;
  for (const x of ['https', ...(D.box.scheme === 'http' ? ['http'] : [])]) { if (!on) { if (s.protocol.isProtocolHandled(x)) s.protocol.unhandle(x); continue; } s.protocol.handle(x, (q) => (bases(d.box).includes(origin(q.url)) ? d.local.handle(q) : s.fetch(q, { bypassCustomProtocolHandlers: true }))); }
}

/** Signed in, and the box answers: the list, the way from outside, the editor itself, the projects. */
let caring = false;
async function after(force) {
  const d = D; if (!d || caring || !d.user || !d.wire || d.front) return; caring = true;
  try {
    const x = await d.wire.call('/ide/-/data/'); if (d !== D) return; d.kit.put(x); d.name = x.me.name; tell(); if (d.link === 'near' && (force || !d.keyAt || Date.now() - d.keyAt > 6 * 36e5)) await key(d).catch(() => {});
    if (mine().keep && (force || !d.kitAt || Date.now() - d.kitAt > 36e5)) { d.kitAt = Date.now() - 33e5; await d.kit.update(async (p, how) => (how === 'json' ? d.wire.call(p) : Buffer.from(await (await d.wire.call(p, { raw: true })).arrayBuffer())), (n, all) => { d.kitting = n < all ? `${n} of ${all}` : ''; tell(); }); d.kitAt = Date.now(); }
  } catch (e) { d.kitErr = e.message; if (d.wire.out && !(await d.wire.call('/ide/-/data/').then(() => true, () => !d.wire.out))) out(); } finally { caring = false; d.kitting = ''; }
  if (d === D) for (const n of d.projects.keys()) if (d === D) await round(n);
}
async function key(d) {
  const old = d.box.away && d.box.away.url ? (await d.ses.cookies.get({ url: d.box.away.url + '/', name: d.box.away.cookie }))[0] : null, r = await d.wire.call('/api/v1/desktop/away', { method: 'POST', form: { name: PC, have: old ? old.value : '' } }); d.keyAt = Date.now(); if (d !== D) return;
  if (!r.url || !/^https:\/\//.test(r.url)) { put({ why: r.why || 'closed', away: null }); return; }
  const url = origin(r.url); await d.ses.cookies.set({ url: url + '/', name: r.cookie, value: r.key, path: '/', secure: true, httpOnly: true, sameSite: 'lax', expirationDate: Date.parse(r.until) / 1000 }); put({ why: '', away: { url, cookie: r.cookie, until: r.until } }); await carry(lan(d.box), url); tell();
}

// ------------------------------------------------------------------ who sits here
async function entered() {
  const d = D; if (!d || d.front || d.entering || d.user) return; d.entering = true;
  try {
    const x = await new Wire({ net: (u, o) => d.ses.fetch(u, { ...o, bypassCustomProtocolHandlers: true, credentials: 'include' }), base: () => d.base, token: async () => '' }).call('/ide/-/data/'); if (d !== D || d.user) return;
    d.user = x.me.user; put({ user: d.user, in: true }); settle(); d.kit.put(x); d.name = x.me.name; send('state', await state()); after(true);
  } catch (e) { if (e.status === 404 || e.status === 403) toast('This account may not use EasyCode. An admin gives you the developer role.', true); } finally { d.entering = false; }
}
/** The box says: not signed in. What is kept here is closed until this person is back. */
async function out() { if (!D || !D.user) return; D.user = ''; put({ in: false }); quiet(); D.local = new Local({ kit: D.kit }); send('state', await state()); }
async function signout({ remove = false } = {}) {
  const d = D, me = mine(), roots = [...d.projects.values()].map((f) => f.root); if (!d) return; term.end();
  if (d.link !== 'off' && d.wire) { try { if (d.box.away && d.link === 'near') { const c = (await d.ses.cookies.get({ url: d.box.away.url + '/', name: d.box.away.cookie }))[0]; if (c) await d.wire.call('/api/v1/desktop/away', { method: 'POST', form: { drop: c.value } }); } } catch { /* it ends by itself */ } try { await d.wire.call('/logout/', { method: 'POST', raw: true }); } catch { /* the answer leads to the sign-in page */ } }
  const door = d.box.only ? (await d.ses.cookies.get({ url: d.box.away.url + '/', name: d.box.away.cookie }))[0] : null; quiet(); front(false); await d.ses.clearStorageData({ storages: ['cookies', 'localstorage', 'cachestorage'] }).catch(() => {});
  if (door) await d.ses.cookies.set({ url: d.box.away.url + '/', name: door.name, value: door.value, path: '/', secure: true, httpOnly: true, sameSite: 'lax', expirationDate: door.expirationDate }).catch(() => {});       // signed out, but the way to the sign-in stays open
  if (remove) { for (const r of roots) if (fs.existsSync(path.join(r, MARK))) await bin(r).catch(() => {}); fs.rmSync(where(d.box, d.user), { recursive: true, force: true }); setMine({ keep: undefined, projects: [], root: me.root }); }
  put({ in: false, ...(d.box.only ? {} : { away: null }), tabs: null }); d.user = ''; d.link = ''; d.steady = new Steady({ nets }); d.local = new Local({ kit: d.kit }); send('state', await state()); check();
}

/** A TapTap address, typed far away from the box: its door answers with a public certificate, and says that this computer has no key yet. */
async function tapBox(host) {
  if (!/[a-z]/i.test(host) || !host.includes('.')) return null; const url = `https://${host.toLowerCase()}`, known = store.boxes().find((b) => b.away && origin(b.away.url) === url); if (known) return known;
  try { const r = await net.fetch(url + '/api/v1/desktop/hello', { redirect: 'manual', signal: AbortSignal.timeout(9000) }), w = await r.json(); if (!(r.status === 401 && /key of this box/.test(w.error || '')) && w.app !== 'easyhotspot') return null; } catch { return null; }
  return store.put({ id: crypto.randomUUID(), host: host.toLowerCase(), scheme: 'https', name: host, only: true, away: { url, cookie: '__Host-ehs_door' }, open: true });
}
async function openBox({ id = '', host = '' }) {
  const go = async (b) => { store.setSettings({ last: b.id }); sit(b); await check(); return { ok: true }; }, old = (id && store.box(id)) || null; host = String(host || (old && old.host) || '').trim().replace(/^https?:\/\//i, '').replace(/[/:].*$/, '');
  if (!/^[A-Za-z0-9.-]+$/.test(host)) throw new Error('Type the address of the box, for example 192.168.1.10'); const tap = old && old.only ? old : await tapBox(host); if (tap) return go(tap);
  let who = null; try { who = await hello(host, 4000); } catch { /* port 80 may be closed */ }
  const known = old || store.find({ aid: who && who.aid, host }), pin = store.pin((known && known.aid) || (who && who.aid), known && known.host === host ? host : '') || (who && who.fp) || ''; let m;
  try { m = await meet(host, { pin, https: !who || who.https, timeout: 20000 }); } catch (e) {
    if (known && known.away) return go(known); if (e.code === 'PIN_MISMATCH') return { changed: true, id: known && known.id, host, name: (known && known.name) || (who && who.name) || host }; if (known && known.in) return go(known);
    throw new Error(/EasyHotSpot|update/.test(e.message) ? e.message : `Nothing answers at ${host}. Is the box on, and are you on its network?`);
  }
  if (known && known.aid && m.who.aid && known.aid !== m.who.aid && id) return { changed: true, id: known.id, host, name: known.name || host };
  const b = store.put({ ...(known ? { id: known.id } : {}), host, scheme: m.scheme, aid: m.who.aid || (known && known.aid) || '', name: m.who.name || host, open: true }); store.setPin(m.fp, b.aid, host); return go(b);
}

// ------------------------------------------------------------------ the projects on this computer
function rootFor() { const h = path.join(app.getPath('home'), 'EasyCode'), used = new Set(store.boxes().flatMap((b) => Object.entries(b.users || {}).filter(([u]) => b.id !== D.box.id || u !== D.user).map(([, x]) => x.root))); return used.has(h) ? `${h} (${D.box.name.replace(/[<>:"/\\|?*]/g, '')}, ${D.user})` : h; }
async function keep({ yes, root }) {
  if (yes === undefined) return { root: mine().root || rootFor() }; if (!D.user) return false;
  if (!yes) setMine({ keep: false }); else { root = path.resolve(root || mine().root || rootFor()); if (root === app.getPath('home') || path.dirname(root) === root) throw new Error('Choose a folder of its own, not a whole drive.'); if ((mine().projects || []).length && mine().root !== root) throw new Error('Take the projects off this computer first.'); fs.mkdirSync(root, { recursive: true }); setMine({ keep: true, root }); D.kitAt = 0; for (const w of pages()) { const n = what(new URL(w.getURL() || 'http://x/').pathname).project; if (n) await project({ name: n, on: true }); } after(); }
  send('state', await state()); return true;
}
async function project({ name, on, open, seen }) {
  if (!NAME.test(name || '') || !D || !D.user) return false; const f = D.projects.get(name);
  if (open) return f ? shell.openPath(f.root) : ''; if (seen) { if (f) { f.s.notes = []; f.save(); tell(); } return true; }
  if (on && !f) {
    if (!mine().root) throw new Error('First say where projects may be kept (Settings).'); const root = path.join(mine().root, name); if (fs.existsSync(root) && !fs.existsSync(path.join(root, MARK)) && fs.readdirSync(root).length) throw new Error(`There is another folder with this name: ${root}`);
    setMine({ projects: [...new Set([...(mine().projects || []), name])] }); take(name); soon(name, 50);
  } else if (on === false && f) {
    if (await f.waits().catch(() => 0)) throw new Error('Some changes did not go to the box yet. They would be lost.'); clearTimeout(D.timers.get(name)); const e = D.eyes.get(name); if (e) e.close(); D.eyes.delete(name); D.projects.delete(name); setMine({ projects: (mine().projects || []).filter((x) => x !== name) }); if (fs.existsSync(path.join(f.root, MARK))) await bin(f.root); fs.rmSync(f.dir, { recursive: true, force: true });
  }
  send('state', await state()); return true;
}

// ------------------------------------------------------------------ the window
function createWindow() {
  const w = store.settings().window || {}, there = w.x !== undefined && screen.getAllDisplays().some((d) => w.x >= d.bounds.x - 20 && w.y >= d.bounds.y - 20 && w.x < d.bounds.x + d.bounds.width - 100 && w.y < d.bounds.y + d.bounds.height - 60);
  win = new BrowserWindow({ width: w.width || 1440, height: w.height || 900, ...(there ? { x: w.x, y: w.y } : {}), minWidth: 760, minHeight: 540, title: 'EasyCode', backgroundColor: '#0a120e', autoHideMenuBar: true, icon: ICON, ...(process.platform === 'win32' ? { titleBarStyle: 'hidden', titleBarOverlay: { color: '#0a120e', symbolColor: '#b8cfc3', height: 42 } } : {}), webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true, webviewTag: true } });
  if (w.max) win.maximize(); win.webContents.on('will-navigate', (e) => e.preventDefault()); win.loadFile(path.join(__dirname, '..', 'renderer', 'index.html'));
  win.on('close', async (e) => { store.setSettings({ window: { ...win.getNormalBounds(), max: win.isMaximized() } }); if (quitting) return; e.preventDefault(); for (const p of pages()) if (!(await mayClose(p))) return; if (D && D.link !== 'off') await Promise.race([Promise.all([...D.projects].map(async ([n, f]) => (await f.waits().catch(() => 0)) && round(n))), wait(6000)]); quitting = true; if (win) win.destroy(); });
  win.on('closed', () => { win = null; }); win.on('focus', () => { if (D && D.link === 'off') check(); else if (D) for (const n of D.projects.keys()) soon(n, 1200); });
}
async function mayClose(w) {
  for (let i = 0; i < 12; i++) { if (!(await ask(w, DIRTY))) return true; await wait(350); }
  const { response } = await dialog.showMessageBox(win, { type: 'warning', message: `${w.getTitle().split(' · ')[0]} has changes that are not saved.`, buttons: ['Keep it open', 'Close without saving'], defaultId: 0, cancelId: 0, noLink: true }); return response === 1;
}
const KEYS = (i) => {
  if (i.type !== 'keyDown' || i.alt || !(i.control || i.meta)) return ''; const k = i.key.toLowerCase(); if (k === 'tab') return i.shift ? 'before' : 'next'; if (/^[1-9]$/.test(k) && !i.shift) return 'n' + k;
  return i.shift ? { t: 'back', n: 'home' }[k] || '' : { j: 'term', '=': 'plus', '+': 'plus', '-': 'minus', 0: 'normal' }[k] || '';
};
const tabInfo = (r, w) => ({ path: r.path, key: r.key, name: r.name, from: w.id });
app.on('web-contents-created', (_e, wc) => {
  wc.on('will-attach-webview', (ev, prefs, params) => { delete prefs.preload; Object.assign(prefs, { nodeIntegration: false, nodeIntegrationInSubFrames: false, sandbox: true, webSecurity: true, contextIsolation: true, allowRunningInsecureContent: false }); if (!D || part(D.box) !== params.partition || !bases(D.box).some((b) => (params.src || '').startsWith(b + '/'))) ev.preventDefault(); });
  const inner = () => D && wc.session === D.ses, type = wc.getType();
  wc.setWindowOpenHandler(({ url }) => {
    if (!inner()) { if (win && wc === win.webContents && /^https?:\/\//.test(url)) shell.openExternal(url); return { action: 'deny' }; } const r = decide(wc.getURL(), url, bases(D.box), true);
    if (r.to === 'window' || (r.to === 'no' && !url)) return { action: 'allow', overrideBrowserWindowOptions: { width: 1080, height: 800, autoHideMenuBar: true, backgroundColor: '#ffffff', icon: ICON, webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false } } };
    if (r.to === 'tab') send('tab', tabInfo(r, wc)); else if (r.to === 'home') send('tab', { key: 'home' }); else if (r.to === 'out') shell.openExternal(url); return { action: 'deny' };
  });
  const turn = (e, url, redirect) => {
    if (!inner() || e.isMainFrame === false || type !== 'webview') return; const from = wc.getURL(); if (redirect && !from) return; if (D.knock && /\/outside\/door\//.test(from) && !/\/outside\//.test(url)) { D.knock = false; check().then(tell); }
    const r = decide(from, url, bases(D.box)); if (r.to === 'here' || r.to === 'window' || (redirect && r.to === 'out')) return; if (r.to === 'home' && what(new URL(from || 'http://x/').pathname).key === 'login') return;
    e.preventDefault(); if (r.to === 'tab') send('tab', tabInfo(r, wc)); else if (r.to === 'home') send('tab', { key: 'home' }); else if (r.to === 'out') shell.openExternal(url);
  };
  wc.on('will-navigate', (e) => turn(e, e.url, false)); wc.on('will-redirect', (e) => turn(e, e.url, true)); wc.on('will-prevent-unload', (e) => { if (type === 'webview') e.preventDefault(); });       // asked before, in closing
  if (type === 'webview') {
    wc.on('did-navigate', (_x, url, code) => {
      if (!inner()) return; const u = new URL(url), k = what(u.pathname + u.search); if (code >= 502 && !D.front) { D.fails.set(wc.id, { url, at: Date.now() }); return void check(); } D.fails.delete(wc.id);
      if (k.key === 'login') { if (!D.front && u.pathname === '/login/') out(); return; } if (code < 400 && !D.user) entered(); if (code < 400 && k.project && D.user && mine().keep && !D.front && !D.projects.has(k.project)) project({ name: k.project, on: true }).catch((e) => toast(e.message, true));
    });
    wc.on('did-fail-load', (_x, code, _t, url, main) => { if (main && inner() && code !== -3) { D.fails.set(wc.id, { url, at: Date.now() }); check(); } }); wc.on('destroyed', () => D && D.fails.delete(wc.id));
  }
  wc.on('before-input-event', (e, i) => { const k = KEYS(i); if (!k) return; e.preventDefault(); if (k === 'plus' || k === 'minus' || k === 'normal') { if (wc !== (win && win.webContents)) wc.setZoomLevel(k === 'normal' ? 0 : Math.max(-3, Math.min(5, wc.getZoomLevel() + (k === 'plus' ? .5 : -.5)))); } else send('key', k); });
});
function download(_e, item, wc) {
  const dir = app.getPath('downloads'), n = item.getFilename().replace(/[<>:"/\\|?*\x00-\x1f]/g, '_') || 'file', dot = n.lastIndexOf('.'); let to = path.join(dir, n); for (let i = 2; fs.existsSync(to); i++) to = path.join(dir, `${dot > 0 ? n.slice(0, dot) : n} (${i})${dot > 0 ? n.slice(dot) : ''}`);
  item.setSavePath(to); if (wc && !wc.isDestroyed() && !wc.getURL()) send('empty', wc.id); gave.add(to); item.once('done', (_x, st) => (st === 'completed' ? send('done', { name: path.basename(to), path: to }) : st !== 'cancelled' && toast(D && D.front ? 'This download needs the box.' : 'The download broke off.')));
}
app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });

const AUTO = () => path.join(app.getPath('appData'), 'autostart', 'ehs-code.desktop');
function starts(v) {
  const me = { path: process.env.PORTABLE_EXECUTABLE_FILE || process.execPath, args: [] }; if (process.platform !== 'linux') { if (v !== undefined) app.setLoginItemSettings({ openAtLogin: v, ...me }); return app.getLoginItemSettings(me).openAtLogin; }
  if (v === true) { fs.mkdirSync(path.dirname(AUTO()), { recursive: true }); fs.writeFileSync(AUTO(), `[Desktop Entry]\nType=Application\nName=EasyCode\nExec="${process.env.APPIMAGE || process.execPath}"\nX-GNOME-Autostart-enabled=true\n`); } else if (v === false) fs.rmSync(AUTO(), { force: true }); return fs.existsSync(AUTO());
}

function registerIpc() {
  const on = (ch, f) => ipcMain.handle(ch, (e, a) => { if (!win || e.sender !== win.webContents || e.senderFrame !== win.webContents.mainFrame) throw new Error('Not from here.'); return f(a); });
  const view = (b) => ({ id: b.id, aid: b.aid, name: b.name, host: b.host, in: !!b.in, only: !!b.only }), by = (id) => webContents.getAllWebContents().find((w) => w.id === id && D && w.session === D.ses), folder = (name) => { const f = NAME.test(name || '') && D && D.projects.get(name); if (!f || !fs.existsSync(f.root)) throw new Error('Keep this project on the computer first: then a terminal has its folder.'); return f.root; };
  on('near', () => disc.list()); on('look', () => { disc.ask(); return disc.near(); }); on('known', () => store.boxes().map(view)); on('open', openBox); on('again', ({ id, host }) => { const b = id && store.box(id); store.forgetPin(host, ...(b ? [b.host, b.aid] : [])); if (b) store.put({ id, aid: '' }); return openBox({ id, host }); });
  on('switch', async () => { for (const w of pages()) if (!(await mayClose(w))) return false; term.end(); quiet(); front(false); D.gone = true; D = null; store.setSettings({ last: '' }); send('state', await state()); return true; });
  on('state', state); on('sync', () => { if (!D) return; if (D.link !== 'near') { disc.ask(); disc.near(); } check(); for (const n of D.projects.keys()) round(n); }); on('signout', signout); on('keep', keep); on('project', project); on('root', async () => { const r = await dialog.showOpenDialog(win, { title: 'Where should your projects be?', properties: ['openDirectory', 'createDirectory'] }); return r.canceled ? '' : r.filePaths[0]; });
  on('data', async () => { if (!D || !D.user) return null; if (!D.front && D.wire) try { const d = await D.wire.call('/ide/-/data/'); D.kit.put(d); return d; } catch { /* from here, then */ } return { ...(D.kit.data() || { projects: [], me: {} }), offline: true }; });
  on('create', async ({ name, wish }) => { if (!D || D.front) throw new Error('A new project is made in the box, and it does not answer now.'); return D.wire.call('/ide/-/new/', { method: 'POST', form: { name: String(name || ''), wish: String(wish || '') } }); });
  on('settings', (s) => ({ starts: starts((s || {}).starts), version: app.getVersion() })); on('tabs', (t) => { if (!D) return null; if (t) put({ tabs: t }); return D.box.tabs || null; }); on('closing', async (id) => { const w = by(id); return w ? mayClose(w) : true; });
  on('show', ({ path: p }) => { if (gave.has(p)) shell.showItemInFolder(p); }); on('browser', (p) => { if (D) shell.openExternal((D.base || lan(D.box)) + (String(p || '/').startsWith('/') ? p || '/' : '/')); }); on('knock', async () => { if (!D) return; D.knock = true; D.steady = new Steady({ nets }); await check(); send('state', await state()); });
  on('term', ({ name, cols, rows }) => term.open(folder(name), { cols, rows }, (k, d) => send('term', { k, ...d }))); on('type', term.write); on('size', term.size); on('end', term.close); on('runs', (name) => term.runs(folder(name)));
}

app.whenReady().then(() => {
  store = new Store(app.getPath('userData')); Menu.setApplicationMenu(Menu.buildFromTemplate([{ role: 'editMenu' }, { label: 'View', submenu: [{ role: 'togglefullscreen' }, { role: 'toggleDevTools' }] }])); const last = store.box(store.settings().last); if (last) sit(last);
  registerIpc(); disc.on('box', (w) => { send('box', w); if (D && D.link !== 'near' && w.aid === D.box.aid) check(); }); disc.on('error', () => disc.near()); disc.start(); if (D) check().then(tell); createWindow(); setTimeout(() => { if (!D && !disc.list().length) disc.near(); }, 3000);
  setInterval(() => { if (D) check(); }, 9000); setInterval(() => { if (D && D.link !== 'off' && D.user) after(); }, 75000); setInterval(() => { if (D && D.link !== 'off') for (const [n, t] of D.busyAt) if (Date.now() - t < 15000) soon(n, 10); }, 8000); powerMonitor.on('resume', () => check());
  // what programs change deep inside a project (Linux tells only about its top folder)
  setInterval(async () => { if (D && D.link !== 'off' && win && win.isVisible()) for (const n of new Set(pages().map((w) => what(new URL(w.getURL() || 'http://x/').pathname).project))) { const f = D && D.projects.get(n); if (f && !f.running && await f.waits().catch(() => 0)) soon(n, 10); } }, 7000);
});
app.on('window-all-closed', () => { quitting = true; term.end(); disc.stop(); if (D) quiet(); app.quit(); });
