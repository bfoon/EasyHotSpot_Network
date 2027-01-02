// EHS Business Apps — the main process: one box, its office apps in tabs, the files on this computer, and the way home from far away.
//
//   near   the box answers on this network            the pages come from the box
//   away   it answers through TapTap                  the same pages, at the box's address there (apps/outside), with this computer's key
//   off    it does not answer                         the same addresses, answered from this computer (local.js), and sent on later (sync.js)
'use strict';
const { app, BrowserWindow, ipcMain, shell, Menu, session, screen, dialog, powerMonitor, webContents, nativeTheme, net, desktopCapturer } = require('electron');
const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const { Discovery, hello } = require('./discovery');
const { meet, fpOf } = require('./boxapi');
const { Store } = require('./store');
const { Sync } = require('./sync');
const { Remote } = require('./remote');
const { Kit } = require('./kit');
const { Local } = require('./local');
const { what, decide } = require('./route');
const { Steady, isHard, nets } = require('./steady');

if (process.env.EHS_BUSINESS_DATA) app.setPath('userData', process.env.EHS_BUSINESS_DATA);
if (!app.requestSingleInstanceLock()) app.quit();
app.setAppUserModelId('gm.easysolutions.ehsbusiness');
nativeTheme.themeSource = 'light';

let win = null, store = null, D = null, quitting = false, openLater = '';
const disc = new Discovery(), rooms = new Map(), ICON = path.join(__dirname, '..', 'renderer', 'icon.png'), PC = os.hostname().replace(/[^\p{L}\p{N} .-]/gu, '').slice(0, 24) || 'computer';
const send = (ch, d) => { if (win && !win.isDestroyed()) win.webContents.send(ch, d); };
const toast = (text, more = {}) => send('toast', { text, ...more });
const wait = (ms) => new Promise((ok) => setTimeout(ok, ms));
const origin = (url) => { try { return new URL(url).origin; } catch { return ''; } };
const part = (b) => `persist:ehsb-${b.id.replace(/[^A-Za-z0-9_.-]/g, '_')}`;
const lan = (b) => `${b.scheme || 'https'}://${b.host}`;
const bases = (b) => [lan(b), ...(b.away && b.away.url ? [origin(b.away.url)] : [])];
const pages = () => (D ? webContents.getAllWebContents().filter((w) => !w.isDestroyed() && w.getType() === 'webview' && w.session === D.ses) : []);
const ask = (wc, js, ms = 2500) => Promise.race([wc.executeJavaScript(js, true).catch(() => null), wait(ms).then(() => null)]);

// ------------------------------------------------------------------ the room of a box: its cookies, its certificate, who may what
const MAY = new Set(['media', 'notifications', 'fullscreen', 'clipboard-read', 'clipboard-sanitized-write', 'pointerLock', 'speaker-selection', 'display-capture', 'screen-wake-lock']);
function room(b) {
  if (rooms.has(b.id)) return rooms.get(b.id);
  const s = session.fromPartition(part(b)), box = () => store.box(b.id) || b, own = (url) => bases(box()).includes(origin(url));
  rooms.set(b.id, s);
  s.setUserAgent(`${s.getUserAgent().replace(/ (EHS Business Apps|ehs-business|Electron)\/\S+/gi, '')} EHS-Business/${app.getVersion()}`);
  s.setPermissionRequestHandler((_w, x, done, d) => done(MAY.has(x) && own(d.requestingUrl)));
  s.setPermissionCheckHandler((_w, x, o) => MAY.has(x) && own(o));
  // Meeting Notes may also hear what the computer plays (Teams, Zoom): Windows gives that sound, other systems only the picture, which nobody looks at
  s.setDisplayMediaRequestHandler((q, done) => { if (!own(q.securityOrigin)) return done({}); desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width: 0, height: 0 } }).then((l) => done(l.length ? { video: l[0], ...(process.platform === 'win32' ? { audio: 'loopback' } : {}) } : {}), () => done({})); });
  // the box signs its certificate itself: good only when it is the one it always had. TapTap's address has a public one: the usual rules
  s.setCertificateVerifyProc((q, done) => { const pin = q.hostname === box().host && !box().only ? store.pin(box().aid, box().host) : ''; done(pin ? (fpOf(q.certificate) === pin ? 0 : -2) : -3); });
  s.webRequest.onBeforeRequest((d, done) => {                      // something made without the box has its real number now
    const a = D && D.ses === s && D.sync && !D.front ? D.sync.base.alias : null, m = a && /local-[0-9a-f-]{36}/.exec(d.url); done(m && a[m[0]] ? { redirectURL: d.url.split(m[0]).join(a[m[0]]) } : {});
  });
  s.webRequest.onCompleted((d) => { if (D && D.ses === s && !D.front && !d.fromCache && d.statusCode < 500 && d.url.startsWith(D.base + '/')) D.steady.proof();
    if (D && D.ses === s && !D.front && d.method !== 'GET' && d.statusCode < 400 && /\/files\//.test(d.url) && !d.url.includes('/uploads/')) soon(1200); });
  s.on('will-download', download);
  return s;
}

// ------------------------------------------------------------------ the desk: the box in use, and what is known about it
const where = (b, user) => path.join(app.getPath('userData'), 'boxes', b.id, crypto.createHash('sha1').update(user || '-').digest('hex').slice(0, 12));
const mine = () => (D && D.user ? (D.box.users || {})[D.user] || {} : {});
const put = (rec) => { D.box = store.put({ id: D.box.id, ...rec }); };
const setMine = (rec) => put({ users: { ...(D.box.users || {}), [D.user]: { ...mine(), ...rec } } });

function sit(b) {
  if (D) { D.gone = true; quiet(); front(false); }
  D = { box: b, ses: room(b), link: '', steady: new Steady({ nets }), user: b.in ? b.user : '', name: '', sync: null, kit: null, local: null, front: false, step: '', fails: new Map(), clash: {}, pulled: new Set(), seen: {} };
  D.local = new Local({ sync: null, kit: { static: () => null } });
  if (D.user) settle();
}
const quiet = () => { if (D && D.sync) { D.sync.stop(); D.sync = null; } if (D && D.watch) { D.watch.close(); D.watch = null; } clearTimeout(D && D.timer); };

/** This person's kit, and the folder when files are kept here. */
function settle() {
  const dir = where(D.box, D.user), me = mine(), desk = D; quiet();
  D.kit = new Kit(path.join(dir, 'kit')); D.name = (D.kit.data() || { me: {} }).me.name || D.user; try { D.seen = JSON.parse(fs.readFileSync(path.join(dir, 'seen.json'), 'utf8')); } catch { D.seen = {}; }
  D.remote = new Remote({ net: (u, o) => desk.ses.fetch(u, { ...o, bypassCustomProtocolHandlers: true, credentials: 'include' }), base: () => (desk.gone ? '' : desk.base || ''), token: () => cookie('ehs_csrf', desk.base) });
  if (me.keep && me.root) {
    const s = D.sync = new Sync({ root: me.root, state: path.join(dir, 'sync.json'), remote: D.remote, pc: PC, trash: bin, ask: many, on: (k, d) => heard(desk, k, d) });
    if (me.max) s.base.max = me.max; watchFolder();
  }
  D.local = new Local({ sync: D.sync, kit: D.kit, seen: () => D.seen, act: { changed: () => { tell(); }, open: openHere, trash: bin } });
}
const cookie = async (name, base) => { const [c] = await D.ses.cookies.get({ url: base + '/', name }); return c ? c.value : ''; };

async function bin(p) {
  try { await shell.trashItem(p); } catch { const to = path.join(app.getPath('userData'), 'bin', new Date().toISOString().slice(0, 10)); fs.mkdirSync(to, { recursive: true }); const f = path.join(to, `${Date.now()}-${path.basename(p)}`); fs.copyFileSync(p, f); fs.rmSync(p); }
}
async function openHere(p, runs) { if (runs) { shell.showItemInFolder(p); return 'Shown in its folder'; } return (await shell.openPath(p)) || ''; }
async function many(kind, n) {
  if (!win) return null;
  const { response } = await dialog.showMessageBox(win, { type: 'warning', title: 'Many files were deleted', message: kind === 'box' ? `${n} files are gone from the folder on this computer. Delete them in the box too?` : `${n} files were deleted in the box. Move them to the recycle bin of this computer too?`,
    detail: 'If this was not on purpose, keep them.', buttons: ['Keep the files', kind === 'box' ? 'Delete in the box' : 'To the recycle bin', 'Ask me later'], defaultId: 0, cancelId: 2, noLink: true });
  return [false, true, null][response];
}

function heard(desk, k, d) {
  if (desk !== D) return;
  if (k === 'conflict') { D.clash[d.id] = d.copy; toast(`Two people changed “${path.basename(d.rel)}”. Yours is now “${path.basename(d.copy)}”, beside it.`, { long: true }); } else if (k === 'step') { if (d.what === 'down') { const id = Object.keys(D.sync.base.files).find((x) => D.sync.base.files[x].rel === d.rel); if (id) D.pulled.add(id); } } else if (k === 'again') return void soon(300);
  tell();
}
function watchFolder() {
  try { D.watch = fs.watch(mine().root, { recursive: true }, (_e, f) => { if (f && !/(^|[\\/])\.ehs-/.test(f)) { soon(2500); tell(); } }); D.watch.on('error', () => {}); } catch { /* it is looked at every minute anyway */ }
}
/** A round of the sync in a moment (and one every minute). */
function soon(ms) { if (!D || !D.sync) return; clearTimeout(D.timer); const desk = D; D.timer = setTimeout(() => desk === D && round(), ms); }
async function round(quick) {
  const d = D; if (!d || !d.sync || !d.base || (d.link === 'off' && !d.step)) return false;
  try { d.busy = true; tell(); await d.sync.run(quick); d.err = ''; return true; } catch (e) { d.err = e.constructor.name === 'Offline' ? '' : e.message; if (d.remote.out && !quick) check(); return false; } finally { d.busy = false; tell(); }
}

let told = 0;
function tell() { if (!told) told = setTimeout(async () => { told = 0; send('state', await state()); }, 250); }
async function state() {
  if (!D) return { box: null };
  const b = D.box, me = mine(), s = D.sync;
  return { box: { id: b.id, name: b.name, host: b.host, base: D.base || lan(b), partition: part(b) }, in: !!D.user, user: D.user, name: D.name, link: D.link, joining: D.step, keep: me.keep, root: me.root || '', other: !!D.other,
    sync: s ? { busy: !!D.busy, todo: s.todo || null, at: s.at, waits: await s.waits().catch(() => 0), problems: Object.entries(s.problems).slice(0, 30), err: D.err || '', spaces: Object.entries(s.base.spaces).map(([id, x]) => ({ id, name: x.name, team: x.team, on: !s.base.off.includes(id) })), max: s.base.max } : null,
    shut: !!D.shut && D.link === 'off', door: !!D.knock, away: { url: (b.away && b.away.url) || '', why: b.why || '', until: (b.away && b.away.until) || '' } };
}

// ------------------------------------------------------------------ near, away, or off
async function reach() {
  const b = D.box, d = D; D.other = false; D.hard = !!b.only;
  if (!b.only) try { const m = await meet(b.host, { pin: store.pin(b.aid, b.host), https: b.scheme !== 'http', timeout: 8000 }); if (!b.aid || m.who.aid === b.aid) { if (m.who.name && m.who.name !== b.name) put({ name: m.who.name }); return 'near'; } } catch (e) { d.hard = isHard(e); if (e.code === 'PIN_MISMATCH') { d.other = true; d.hard = true; } }
  const n = disc.list().find((w) => w.aid && w.aid === b.aid && w.from !== b.host && Date.now() - w.seen < 40000);
  if (n && (d.hard || !d.link || d.link === 'off' || d.steady.fails >= 2) && await moved(n.from)) return 'near';          // a slow answer is no reason to go to its other address
  if (b.away && b.away.url) try { const r = await D.ses.fetch(b.away.url + '/api/v1/desktop/hello', { bypassCustomProtocolHandlers: true, credentials: 'include', signal: AbortSignal.timeout(9000) }); d.shut = r.status === 401; if (d.shut) return d.knock || !d.user ? 'away' : 'off'; const w = await r.json(); if (w.app === 'easyhotspot' && (!b.aid || w.aid === b.aid)) { d.other = d.knock = false; if (!b.aid && w.aid) { if (w.fp) store.setPin(w.fp, w.aid); put({ aid: w.aid, name: w.name || b.name }); } return 'away'; } } catch { /* no internet, or the door is closed */ }
  return 'off';
}
/** The box has another address on this network: the same certificate must be there, then its sign-in moves along. */
async function moved(host) {
  const b = D.box, pin = store.pin(b.aid); if (!pin) return false;
  try { const m = await meet(host, { pin, timeout: 4000 }); if (m.who.aid !== b.aid) return false; const old = lan(b); store.setPin(pin, host); put({ host, scheme: 'https', only: false }); await carry(old, lan(D.box)); return true; } catch { return false; }
}
/** The sign-in goes along to the other address of the same box. */
async function carry(from, to) {
  if (from === to) return;
  for (const c of await D.ses.cookies.get({ url: from + '/' })) if (!c.name.startsWith('__Host-')) await D.ses.cookies.set({ url: to + '/', name: c.name, value: c.value, path: '/', httpOnly: c.httpOnly, secure: to.startsWith('https'), expirationDate: c.expirationDate, sameSite: c.sameSite }).catch(() => {});
}

let looking = null;
const check = () => (looking = looking || (async () => {
  const d = D; if (!d) return; const seen = await reach(); if (d !== D) return;
  const next = d.steady.next(seen, d.hard); if (d.steady.unsure) { clearTimeout(d.soonCheck); d.soonCheck = setTimeout(() => d === D && check(), 2500); }
  await change(next);
})().catch((e) => console.error('check', e)).finally(() => { looking = null; }));

async function change(next) {
  const d = D, was = d.link, there = next === 'near' ? lan(d.box) : next === 'away' ? origin(d.box.away.url) : ''; if (next === was && (next === 'off' || d.base === there)) { retry(); return; }
  if (d.remote) d.remote.cut();
  if (next === 'off') { d.link = 'off'; d.base = d.base || (bases(d.box).includes(d.box.at) ? d.box.at : lan(d.box)); front(true); tell(); retry(true); return; }
  const base = there, old = d.base || d.box.at || lan(d.box);
  if (old !== base) await carry(old, base);
  if (was || pages().length || (d.sync && (await d.sync.waits().catch(() => 0)))) { if (!d.front) front(true); d.step = 'join'; d.base = base; tell(); await land(old, base); } else d.base = base;
  if (d !== D) return;
  front(false); d.link = next; d.step = ''; put({ at: base }); d.touched = null; tell(); retry(true); after();
}

/** The box is there again: what was written here goes out first, while the pages still write here. Then they go on with the box, without
 *  a reload where that is possible. */
async function land(old, base) {
  const d = D, open = (w) => ask(w, '!!(window.OX&&OX.pending&&OX.pending()&&(OX.flush&&OX.flush(),true))'), busy = async () => { let n = false; for (const w of pages()) if (await open(w)) n = true; return n; }; d.pulled.clear();
  for (let i = 0, till = Date.now() + (old === base ? 25000 : 60000); Date.now() < till; i++) {
    const now = await busy(), ok = d.sync && d.user ? await round(true) : true; if (d !== D) return;
    const left = d.sync ? (await d.sync.waits()) - Object.keys(d.sync.problems).length : 0;
    if (ok && left <= 0 && !now && !(await busy())) break;
    if (!ok && i > 4 && !now) break; await wait(500);
  }
  const s = d.sync, real = (id) => (s && s.base.alias[id]) || id; front(false);
  for (const w of pages()) {
    const u = w.getURL(); if (!u.startsWith('http')) continue; const x = new URL(u), k = what(x.pathname + x.search), id = k.key.startsWith('file:') ? real(k.key.slice(5)) : ''; let to = x.pathname + x.search;
    if (s) { to = to.replace(/local-[0-9a-f-]{36}/g, real); if (x.pathname === '/files/' && x.searchParams.get('d')) { const f = Object.entries(s.base.dirs).find(([, y]) => y.rel === x.searchParams.get('d')); to = f ? `/files/f/${f[0]}/` : '/files/'; } }
    const rel = id && d.clash[id], copy = rel && s ? Object.keys(s.base.files).find((y) => s.base.files[y].rel === rel) : '', mineToo = d.local.touched.has(k.key.slice(5)) || d.local.touched.has(id);
    if (old !== base && await open(w)) { toast(`“${w.getTitle().split(' · ')[0]}” still has a change that is not saved. Copy it before you close it.`, { long: true }); continue; }
    // a meeting that listens is not loaded again: what is said waits on this computer, and goes to the box when its own address answers
    if (old !== base && await ask(w, 'window.EHSBUSY?EHSBUSY():""')) { toast(`“${w.getTitle().split(' · ')[0].replace(/^● /, '')}” goes on listening. Its words wait here until the box is back at its desk address, or until you stop and load it again.`, { long: true }); continue; }
    if (copy && mineToo) { const e = rel.split('.').pop(), o = { ehdoc: 'doc', ehsheet: 'sheet', ehslides: 'slides', ehdesign: 'design' }[e]; to = o ? `/files/office/${o}/${copy}/` : to; await go(w, base + to); continue; }
    if (old !== base || await ask(w, '!!window.EHSLOCAL') || (id && d.pulled.has(id) && !mineToo)) { await go(w, base + to); continue; }
    if (id && mineToo && s.base.files[id]) await ask(w, `window.EHSREV&&EHSREV(${+s.base.files[id].ver});if(window.OX)OX.sha=${JSON.stringify(s.base.files[id].sha)};1`);
    if (s && Object.keys(s.base.alias).length) await ask(w, `if(window.OX)OX.alias=${JSON.stringify(s.base.alias)};1`);
    if (to !== x.pathname + x.search) await ask(w, `history.replaceState(null,"",${JSON.stringify(to)});1`);
    if (k.key === 'home') ask(w, 'window.SUITE_FRESH&&SUITE_FRESH()');
  }
  d.clash = {}; d.local.touched.clear();
}
const go = async (w, url) => { w.loadURL(url).catch(() => {}); };

/** Pages that failed when the line broke are asked for again. */
function retry(now) {
  for (const w of pages()) { const f = D.fails.get(w.id); if (f && (now || Date.now() - f.at > 4000) && D.link) { D.fails.delete(w.id); let u = f.url; const o = origin(u), to = D.base || o; if (o !== to && bases(D.box).includes(o)) u = to + u.slice(o.length); w.loadURL(u).catch(() => {}); } else if (now && D.front) ask(w, 'window.SUITE_FRESH&&SUITE_FRESH()'); }
}

/** Puts this computer in the place of the box, or takes it away again. */
function front(on) {
  if (!D || D.front === on) return; const s = D.ses, d = D; D.front = on;
  for (const x of ['https', ...(D.box.scheme === 'http' ? ['http'] : [])]) {
    if (!on) { if (s.protocol.isProtocolHandled(x)) s.protocol.unhandle(x); continue; }
    s.protocol.handle(x, (q) => (bases(d.box).includes(origin(q.url)) ? d.local.handle(q) : s.fetch(q, { bypassCustomProtocolHandlers: true })));
  }
}

/** Signed in, and the box answers: the kit, the way from outside, the files. */
let caring = false;
async function after(force) {
  const d = D; if (!d || caring || !d.user || !d.remote || d.front) return; caring = true;
  const get = async (p, how) => { const r = await d.remote.call(p, how === 'json' ? {} : { raw: true }); return how === 'json' ? r : how === 'text' ? r.text() : Buffer.from(await r.arrayBuffer()); };
  try {
    const data = await get('/files/apps/data/', 'json'); if (d !== D) return; d.kit.put(data); d.name = data.me.name; tell();
    if (d.link === 'near' && (force || !d.keyAt || Date.now() - d.keyAt > 6 * 36e5)) await key(d).catch(() => {});
    if (force || !d.kitAt || Date.now() - d.kitAt > 36e5) { d.kitAt = Date.now() - 33e5; await d.kit.update(get); d.kitAt = Date.now(); }          // broken off: again in five minutes
  } catch (e) { d.kitErr = e.message; if (d.remote.out && !(await get('/files/apps/data/', 'json').then(() => true, () => !d.remote.out))) out(); } finally { caring = false; }
  if (d === D) round();
}
async function key(d) {
  const old = d.box.away && d.box.away.url ? (await d.ses.cookies.get({ url: d.box.away.url + '/', name: d.box.away.cookie }))[0] : null;
  const r = await d.remote.call('/api/v1/desktop/away', { method: 'POST', form: { name: PC, have: old ? old.value : '' } }); d.keyAt = Date.now(); if (d !== D) return;
  if (!r.url || !/^https:\/\//.test(r.url)) { put({ why: r.why || 'closed', away: null }); return; }
  const url = origin(r.url); await d.ses.cookies.set({ url: url + '/', name: r.cookie, value: r.key, path: '/', secure: true, httpOnly: true, sameSite: 'lax', expirationDate: Date.parse(r.until) / 1000 });
  put({ why: '', away: { url, cookie: r.cookie, until: r.until } }); await carry(lan(d.box), url); tell();
}

// ------------------------------------------------------------------ who sits here
/** A page of the box opened behind the sign-in. */
async function entered() {
  const d = D; if (!d || d.front || d.entering) return; d.entering = true;
  try {
    const data = await new Remote({ net: (u, o) => d.ses.fetch(u, { ...o, bypassCustomProtocolHandlers: true, credentials: 'include' }), base: () => d.base, token: async () => '' }).call('/files/apps/data/'), user = data.me.user;
    if (d !== D || (d.user === user)) return;
    d.user = user; put({ user, in: true }); settle(); d.kit.put(data); d.name = data.me.name; send('state', await state()); after(true);
  } catch { /* no office for this account, or the line broke */ } finally { d.entering = false; }
}
/** The box says: not signed in (a new password, or signed out in a page). What is kept here is closed until this person is back. */
async function out() { if (!D || !D.user) return; D.user = ''; put({ in: false }); quiet(); D.local = new Local({ sync: null, kit: D.kit }); send('state', await state()); }

async function signout({ remove = false } = {}) {
  const d = D, me = mine(); if (!d) return;
  if (d.link !== 'off' && d.remote) {
    try { if (d.box.away) { const c = (await d.ses.cookies.get({ url: d.box.away.url + '/', name: d.box.away.cookie }))[0]; if (c && d.link === 'near') await d.remote.call('/api/v1/desktop/away', { method: 'POST', form: { drop: c.value } }); } } catch { /* it ends by itself */ }
    try { await d.remote.call('/logout/', { method: 'POST', raw: true }); } catch { /* the answer is a way to the sign-in page */ }
  }
  const door = d.box.only ? (await d.ses.cookies.get({ url: d.box.away.url + '/', name: d.box.away.cookie }))[0] : null;       // signed out, but the way to the sign-in stays open
  quiet(); front(false); await d.ses.clearStorageData({ storages: ['cookies', 'localstorage', 'cachestorage'] }).catch(() => {});
  if (door) await d.ses.cookies.set({ url: d.box.away.url + '/', name: door.name, value: door.value, path: '/', secure: true, httpOnly: true, sameSite: 'lax', expirationDate: door.expirationDate }).catch(() => {});
  if (remove && me.root && fs.existsSync(path.join(me.root, '.ehs-business'))) { try { await shell.trashItem(me.root); } catch { /* it stays */ } fs.rmSync(where(d.box, d.user), { recursive: true, force: true }); setMine({ keep: undefined, root: '' }); }
  put({ in: false, ...(d.box.only ? {} : { away: null }), tabs: null }); D.user = ''; D.link = ''; D.steady = new Steady({ nets }); D.local = new Local({ sync: null, kit: D.kit || { static: () => null } }); send('state', await state()); check();
}

/** A TapTap address, typed far away from the box: its door answers with a public certificate, and says that this computer has no key yet. */
async function tapBox(host) {
  if (!/[a-z]/i.test(host) || !host.includes('.')) return null; const url = `https://${host.toLowerCase()}`, known = store.boxes().find((b) => b.away && origin(b.away.url) === url); if (known) return known;
  try { const r = await net.fetch(url + '/api/v1/desktop/hello', { redirect: 'manual', signal: AbortSignal.timeout(9000) }), w = await r.json(); if (!(r.status === 401 && /key of this box/.test(w.error || '')) && w.app !== 'easyhotspot') return null; } catch { return null; }
  return store.put({ id: crypto.randomUUID(), host: host.toLowerCase(), scheme: 'https', name: host, only: true, away: { url, cookie: '__Host-ehs_door' }, open: true });
}
async function openBox({ id = '', host = '' }) {
  const old = (id && store.box(id)) || null; host = String(host || (old && old.host) || '').trim().replace(/^https?:\/\//i, '').replace(/[/:].*$/, '');
  if (!/^[A-Za-z0-9.-]+$/.test(host)) throw new Error('Type the address of the box, for example 192.168.1.10');
  const tap = old && old.only ? old : await tapBox(host); if (tap) { store.setSettings({ last: tap.id }); sit(tap); await check(); return { ok: true }; }
  let who = null; try { who = await hello(host, 4000); } catch { /* port 80 may be closed */ }
  const known = old || store.find({ aid: who && who.aid, host }), pin = store.pin((known && known.aid) || (who && who.aid), known && known.host === host ? host : '') || (who && who.fp) || ''; let m;
  try { m = await meet(host, { pin, https: !who || who.https, timeout: 20000 }); } catch (e) {
    if (known && known.away) { store.setSettings({ last: known.id }); sit(known); await check(); return { ok: true }; }
    if (e.code === 'PIN_MISMATCH') return { changed: true, id: known && known.id, host, name: (known && known.name) || (who && who.name) || host };
    if (known && known.in) { store.setSettings({ last: known.id }); sit(known); await check(); return { ok: true }; }
    throw new Error(/EasyHotSpot|update/.test(e.message) ? e.message : `Nothing answers at ${host}. Is the box on, and are you on its network?`);
  }
  if (known && known.aid && m.who.aid && known.aid !== m.who.aid && id) return { changed: true, id: known.id, host, name: known.name || host };
  const b = store.put({ ...(known ? { id: known.id } : {}), host, scheme: m.scheme, aid: m.who.aid || (known && known.aid) || '', name: m.who.name || host, open: true });
  store.setPin(m.fp, b.aid, host); store.setSettings({ last: b.id }); sit(b); await check(); return { ok: true };
}

// ------------------------------------------------------------------ files on this computer: yes or no, where, which
function rootFor() { const h = path.join(app.getPath('home'), 'EHS Business Apps'), used = new Set(store.boxes().flatMap((b) => Object.entries(b.users || {}).filter(([u]) => b.id !== D.box.id || u !== D.user).map(([, x]) => x.root))); return used.has(h) ? `${h} (${D.box.name.replace(/[<>:"/\\|?*]/g, '')}, ${D.user})` : h; }
async function keep({ yes, root, off, max, info }) {
  if (info) { const t = await D.remote.tree(), size = t.files.reduce((a, f) => a + f[4], 0), st = await fs.promises.statfs(app.getPath('home')).catch(() => null); return { files: t.files.length, size, free: st ? st.bavail * st.bsize : 0, root: mine().root || rootFor() }; }
  if (yes === false) { quiet(); setMine({ keep: false }); settle(); } else if (yes) {
    root = path.resolve(root || mine().root || rootFor()); if (root === app.getPath('home') || path.dirname(root) === root) throw new Error('Choose a folder of its own, not a whole drive.');
    const was = mine().root; if (was && was !== root) fs.rmSync(path.join(where(D.box, D.user), 'sync.json'), { force: true });      // another place: it is compared and filled anew
    if (!mine().root || was !== root) { const have = fs.existsSync(root) ? fs.readdirSync(root).filter((x) => !x.startsWith('.')) : []; if (have.length && !fs.existsSync(path.join(root, '.ehs-business'))) root = path.join(root, 'EHS Business Apps'); }
    fs.mkdirSync(root, { recursive: true }); setMine({ keep: true, root }); settle();
  }
  if (D.sync && (off || max)) { if (off) D.sync.base.off = off; if (max) { D.sync.base.max = max; setMine({ max }); } D.sync.save(); }
  soon(50); send('state', await state()); return true;
}

// ------------------------------------------------------------------ the window
function createWindow() {
  const w = store.settings().window || {}, there = w.x !== undefined && screen.getAllDisplays().some((d) => w.x >= d.bounds.x - 20 && w.y >= d.bounds.y - 20 && w.x < d.bounds.x + d.bounds.width - 100 && w.y < d.bounds.y + d.bounds.height - 60);
  win = new BrowserWindow({ width: w.width || 1380, height: w.height || 880, ...(there ? { x: w.x, y: w.y } : {}), minWidth: 760, minHeight: 540, title: 'EHS Business Apps', backgroundColor: '#e7e9e2', autoHideMenuBar: true, icon: ICON,
    ...(process.platform === 'win32' ? { titleBarStyle: 'hidden', titleBarOverlay: { color: '#dfe3db', symbolColor: '#26332b', height: 44 } } : {}),
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true, webviewTag: true } });
  if (w.max) win.maximize();
  win.webContents.on('will-navigate', (e) => e.preventDefault());
  win.loadFile(path.join(__dirname, '..', 'renderer', 'index.html'));
  win.on('close', async (e) => {
    store.setSettings({ window: { ...win.getNormalBounds(), max: win.isMaximized() } }); if (quitting) return; e.preventDefault();
    for (const w of pages()) if (!(await mayClose(w))) return;
    if (D && D.link !== 'off' && D.sync && (await D.sync.waits().catch(() => 0))) await Promise.race([round(true), wait(6000)]);
    quitting = true; if (win) win.destroy();
  });
  win.on('closed', () => { win = null; }); win.on('focus', () => { if (D && D.link === 'off') check(); else soon(1500); });
}
/** Nothing unsaved in this page, or its person says it may go. */
async function mayClose(w) {
  const doing = await ask(w, 'window.EHSBUSY?EHSBUSY():""');          // a meeting that listens
  if (doing) return (await dialog.showMessageBox(win, { type: 'warning', message: `Close “${w.getTitle().split(' · ')[0].replace(/^● /, '')}”?`, detail: `${doing} What was said so far stays.`, buttons: ['Keep it open', 'Stop and close'], defaultId: 0, cancelId: 0, noLink: true })).response === 1;
  for (let i = 0; i < 12; i++) { if (!(await ask(w, '!!(window.OX&&OX.pending&&OX.pending())'))) return true; await wait(350); }
  const { response } = await dialog.showMessageBox(win, { type: 'warning', message: `“${w.getTitle().split(' · ')[0]}” is not saved yet.`, detail: 'The box did not take the last change.', buttons: ['Keep it open', 'Close without saving'], defaultId: 0, cancelId: 0, noLink: true });
  return response === 1;
}

const KEYS = (i) => {
  if (i.type !== 'keyDown' || i.alt || !(i.control || i.meta)) return '';
  const k = i.key.toLowerCase(); if (k === 'tab') return i.shift ? 'before' : 'next'; if (/^[1-9]$/.test(k) && !i.shift) return 'n' + k;
  return i.shift ? { t: 'back' }[k] || '' : { t: 'new', n: '', w: 'close', r: 'reload', '=': 'plus', '+': 'plus', '-': 'minus', 0: 'normal' }[k] || '';
};
const tabInfo = (r, w) => ({ path: r.path, key: r.key, app: r.app, name: r.name, from: w.id });
app.on('web-contents-created', (_e, wc) => {
  wc.on('will-attach-webview', (ev, prefs, params) => {
    delete prefs.preload; Object.assign(prefs, { nodeIntegration: false, nodeIntegrationInSubFrames: false, sandbox: true, webSecurity: true, contextIsolation: true, allowRunningInsecureContent: false, plugins: true });
    if (!D || part(D.box) !== params.partition || !bases(D.box).some((b) => (params.src || '').startsWith(b + '/'))) ev.preventDefault();
  });
  const inner = () => D && wc.session === D.ses, type = wc.getType();
  wc.setWindowOpenHandler(({ url }) => {
    if (!inner()) return { action: 'deny' };
    const r = decide(wc.getURL(), url, bases(D.box), true);
    if (r.to === 'window' || (r.to === 'no' && !url)) return { action: 'allow', overrideBrowserWindowOptions: { width: 1080, height: 800, autoHideMenuBar: true, backgroundColor: '#ffffff', icon: ICON, webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false } } };
    if (r.to === 'tab') send('tab', tabInfo(r, wc)); else if (r.to === 'home') send('tab', { key: 'home' }); else if (r.to === 'out') shell.openExternal(url);
    return { action: 'deny' };
  });
  const turn = (e, url, redirect) => {
    if (!inner() || e.isMainFrame === false) return; const from = wc.getURL(); if (redirect && !from) return;
    if (D.knock && /\/outside\/door\//.test(from) && !/\/outside\//.test(url)) { D.knock = false; check().then(tell); }
    const r = decide(from, url, bases(D.box)); if (r.to === 'here' || r.to === 'window' || (redirect && r.to === 'out')) return;
    if (r.to === 'home') { const h = what(new URL(from || 'http://x/').pathname).key; if (h === 'login') return; if (h === 'home') { if (/^\/files\/apps\//.test(new URL(url).pathname)) return; e.preventDefault(); wc.loadURL(origin(url) + '/files/apps/').catch(() => {}); return; } }
    e.preventDefault(); if (r.to === 'tab') send('tab', tabInfo(r, wc)); else if (r.to === 'home') send('tab', { key: 'home' }); else if (r.to === 'out') shell.openExternal(url);
    if (type === 'window' && wc !== (win && win.webContents)) { const w = BrowserWindow.fromWebContents(wc); if (w) w.close(); }
  };
  wc.on('will-navigate', (e) => turn(e, e.url, false)); wc.on('will-redirect', (e) => turn(e, e.url, true));
  wc.on('will-prevent-unload', (e) => { if (type === 'webview') e.preventDefault(); });       // asked before, in closing
  if (type === 'webview') {
    wc.on('did-navigate', (_x, url, code) => {
      if (!inner()) return; const u = new URL(url), k = what(u.pathname + u.search).key;
      if (code >= 502 && !D.front) { D.fails.set(wc.id, { url, at: Date.now() }); return void check(); }
      D.fails.delete(wc.id); if (k === 'login') { if (!D.front && u.pathname === '/login/') out(); return; }
      if (code < 400 && !D.user) entered();
      if (k.startsWith('file:') && D.user) { D.seen[k.slice(5)] = Date.now(); try { fs.writeFileSync(path.join(where(D.box, D.user), 'seen.json'), JSON.stringify(Object.fromEntries(Object.entries(D.seen).sort((a, b) => b[1] - a[1]).slice(0, 200)))); } catch { /* */ } }
    });
    wc.on('did-fail-load', (_x, code, _t, url, main) => { if (main && inner() && code !== -3) { D.fails.set(wc.id, { url, at: Date.now() }); check(); } });
    wc.on('destroyed', () => D && D.fails.delete(wc.id));
  }
  wc.on('before-input-event', (e, i) => {
    const k = KEYS(i); if (!k) return; e.preventDefault();
    if (k === 'plus' || k === 'minus' || k === 'normal') { if (wc !== (win && win.webContents)) wc.setZoomLevel(k === 'normal' ? 0 : Math.max(-3, Math.min(5, wc.getZoomLevel() + (k === 'plus' ? .5 : -.5)))); } else if (k === 'reload') { if (type === 'webview') wc.reload(); } else send('key', k);
  });
});

function download(_e, item, wc) {
  const dir = app.getPath('downloads'), n = item.getFilename().replace(/[<>:"/\\|?*\x00-\x1f]/g, '_') || 'file', dot = n.lastIndexOf('.'); let to = path.join(dir, n);
  for (let i = 2; fs.existsSync(to); i++) to = path.join(dir, `${dot > 0 ? n.slice(0, dot) : n} (${i})${dot > 0 ? n.slice(dot) : ''}`);
  item.setSavePath(to); if (wc && !wc.isDestroyed() && !wc.getURL()) send('empty', wc.id);
  item.once('done', (_x, st) => (st === 'completed' ? send('done', { name: path.basename(to), path: to }) : st !== 'cancelled' && toast(D && D.front ? 'This download needs the box.' : 'The download broke off.')));
  gave.add(to);
}
const gave = new Set();

// ------------------------------------------------------------------ a file from this computer's own file manager
const OWN = /\.(ehdoc|ehsheet|ehslides|ehdesign)$/i;
async function openFile(p) {
  if (!p || !fs.existsSync(p)) return; if (!D || !D.user) { openLater = p; return; }
  const s = D.sync; if (!s) return toast('To open files of this computer, let the app keep your files here (Settings).', { long: true });
  let rel = path.relative(s.root, p).split(path.sep).join('/').normalize('NFC');
  if (rel.startsWith('..') || path.isAbsolute(rel)) { rel = (await s.create(D.local.main(), path.basename(p), fs.readFileSync(p))).rel; toast(`A copy of “${path.basename(p)}” is in My files now.`); }
  let f = (await s.list()).files.find((x) => x.rel === rel); if (!f) return;
  if (f.id.startsWith('local-') && !D.front) { await round(); f = { ...f, id: s.base.alias[f.id] || (Object.entries(s.base.files).find(([, b]) => b.rel === rel) || [])[0] }; if (!f.id) return toast('It could not go to the box yet. Try again in a moment.'); }
  send('go', D.local.url(f.id, rel)); if (win) { if (win.isMinimized()) win.restore(); win.focus(); }
}
app.on('second-instance', (_e, argv) => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } openFile(argv.slice(1).find((a) => OWN.test(a))); });

// ------------------------------------------------------------------ with the computer
const AUTO = () => path.join(app.getPath('appData'), 'autostart', 'ehs-business.desktop');
function starts(v) {
  const me = { path: process.env.PORTABLE_EXECUTABLE_FILE || process.execPath, args: [] };
  if (process.platform !== 'linux') { if (v !== undefined) app.setLoginItemSettings({ openAtLogin: v, ...me }); return app.getLoginItemSettings(me).openAtLogin; }
  if (v === true) { fs.mkdirSync(path.dirname(AUTO()), { recursive: true }); fs.writeFileSync(AUTO(), `[Desktop Entry]\nType=Application\nName=EHS Business Apps\nExec="${process.env.APPIMAGE || process.execPath}"\nX-GNOME-Autostart-enabled=true\n`); } else if (v === false) fs.rmSync(AUTO(), { force: true });
  return fs.existsSync(AUTO());
}

function registerIpc() {
  const on = (ch, f) => ipcMain.handle(ch, (e, a) => { if (!win || e.sender !== win.webContents) throw new Error('Not from here.'); return f(a); });
  const view = (b) => ({ id: b.id, aid: b.aid, name: b.name, host: b.host, in: !!b.in }), by = (id) => webContents.getAllWebContents().find((w) => w.id === id && D && w.session === D.ses);
  on('near', () => disc.list()); on('look', () => { disc.ask(); return disc.near(); }); on('known', () => store.boxes().map(view));
  on('open', openBox); on('again', ({ id, host }) => { const b = id && store.box(id); store.forgetPin(host, ...(b ? [b.host, b.aid] : [])); if (b) store.put({ id, aid: '' }); return openBox({ id, host }); });
  on('switch', async () => { for (const w of pages()) if (!(await mayClose(w))) return false; quiet(); front(false); D.gone = true; D = null; store.setSettings({ last: '' }); send('state', await state()); return true; });
  on('state', state); on('knock', async () => { if (!D) return; D.knock = true; D.steady = new Steady({ nets }); await check(); send('state', await state()); }); on('sync', () => { if (D && D.link !== 'near') { disc.ask(); disc.near(); } check(); round(); }); on('signout', signout); on('keep', keep);
  on('data', async () => { if (!D || !D.user) return null; if (!D.front && D.remote) try { const d = await D.remote.call('/files/apps/data/'); D.kit.put(d); return d; } catch { /* from here, then */ } return D.sync ? D.local.home() : { ...(D.kit.data() || { apps: [], recent: [], me: {} }), offline: true, recent: [] }; });
  on('folder', async (o) => { if (o && o.open) return shell.openPath(mine().root); const r = await dialog.showOpenDialog(win, { title: 'Where should your files be?', properties: ['openDirectory', 'createDirectory'] }); return r.canceled ? '' : r.filePaths[0]; });
  on('settings', (s) => { const { starts: v } = s || {}; return { starts: starts(v), version: app.getVersion() }; });
  on('tabs', (t) => { if (!D) return null; if (t) put({ tabs: t }); return D.box.tabs || null; });
  on('closing', async (id) => { const w = by(id); return w ? mayClose(w) : true; });
  on('show', ({ path: p, open }) => { if (!gave.has(p)) return; if (open && !require('./local').RUNS.test(p)) shell.openPath(p); else shell.showItemInFolder(p); });
  on('browser', (p) => { if (D) shell.openExternal((D.base || lan(D.box)) + (String(p || '/').startsWith('/') ? p || '/' : '/')); });
  on('ready', () => { const p = openLater; openLater = ''; if (p) openFile(p); });
}

app.whenReady().then(() => {
  store = new Store(app.getPath('userData'));
  Menu.setApplicationMenu(Menu.buildFromTemplate([{ role: 'editMenu' }, { label: 'View', submenu: [{ role: 'togglefullscreen' }, { role: 'toggleDevTools' }] }]));
  const last = store.box(store.settings().last); if (last) sit(last); openLater = process.argv.slice(1).find((a) => OWN.test(a)) || '';
  registerIpc(); disc.on('box', (w) => { send('box', w); if (D && D.link !== 'near' && w.aid === D.box.aid) check(); }); disc.on('error', () => disc.near()); disc.start();
  (D ? Promise.race([check(), wait(5000)]) : Promise.resolve()).then(() => tell());
  createWindow(); setTimeout(() => { if (!D && !disc.list().length) disc.near(); }, 3000);
  setInterval(() => { if (D) check(); }, 9000); setInterval(() => { if (D && D.link !== 'off' && D.user) after(); }, 75000);
  powerMonitor.on('resume', () => check());
});
app.on('window-all-closed', () => {quitting = true; disc.stop(); if (D) quiet(); app.quit(); });
