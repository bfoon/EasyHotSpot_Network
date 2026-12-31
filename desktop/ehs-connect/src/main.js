// EHS Connect — the main process: the window, finding boxes, opening one, its certificate, and what stays open.
'use strict';
const { app, BrowserWindow, ipcMain, shell, Notification, Menu, session, screen, net, powerMonitor, webContents } = require('electron');
const fs = require('fs');
const os = require('os');
const crypto = require('crypto');
const path = require('path');
const { Discovery, hello } = require('./discovery');
const { meet, fpOf } = require('./boxapi');
const { Store } = require('./store');
const { Steady, isHard, nets } = require('./steady');

let win = null, store = null;
const disc = new Discovery(), up = new Map(), ready = new Set(), lines = new Map(), keyed = new Map(), PC = os.hostname().replace(/[^\p{L}\p{N} .-]/gu, '').slice(0, 24) || 'computer';
if (process.env.EHS_CONNECT_DATA) app.setPath('userData', process.env.EHS_CONNECT_DATA);
if (!app.requestSingleInstanceLock()) app.quit();
app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
app.setAppUserModelId('gm.easysolutions.ehsconnect');

const send = (ch, d) => { if (win && !win.isDestroyed()) win.webContents.send(ch, d); };
const hostOf = (url) => { try { return new URL(url).hostname; } catch { return ''; } };
const lan = (b) => `${b.scheme || 'https'}://${b.host}`, tap = (b) => (b.away && b.away.url) || '';
/** The address in use: on this network, or, far away, the box's own address at TapTap (System, Open from anywhere). */
const base = (b) => (b.line === 'away' && tap(b)) || lan(b);
const line = (b) => { if (!lines.has(b.id)) { const s = new Steady({ nets }); if (b.line) s.next(b.line); lines.set(b.id, s); } return lines.get(b.id); };
const part = (b) => `persist:ehs-${b.id.replace(/[^A-Za-z0-9_.-]/g, '_')}`;
const view = (b) => ({ id: b.id, aid: b.aid, name: b.name, host: b.host, base: base(b), partition: part(b), open: !!b.open, line: b.line || 'near', away: tap(b), version: b.version, online: up.get(b.id) });

// each box has a store of its own (sign-in, settings), and may ask only for itself
const MAY = new Set(['media', 'notifications', 'fullscreen', 'clipboard-read', 'clipboard-sanitized-write', 'geolocation', 'pointerLock', 'speaker-selection']);
function room(b) {
  const s = session.fromPartition(part(b));
  if (ready.has(b.id)) return s;
  ready.add(b.id);
  s.setUserAgent(`${s.getUserAgent().replace(/ (EHS Connect|ehs-connect|Electron)\/\S+/gi, '')} EHS-Connect/${app.getVersion()}`);
  const own = (url) => { const x = store.box(b.id) || {}; return hostOf(url) === x.host || (tap(x) && hostOf(url) === hostOf(tap(x))); };
  s.webRequest.onCompleted((d) => { const x = store.box(b.id); if (x && !d.fromCache && d.statusCode < 500 && d.url.startsWith(base(x) + '/')) line(x).proof(); });
  s.setPermissionRequestHandler((_wc, what, done, d) => done(MAY.has(what) && own(d.requestingUrl)));
  s.setPermissionCheckHandler((_wc, what, origin) => MAY.has(what) && own(origin));
  return s;
}

/** A TapTap address, typed far away from the box: its door answers with a public certificate, and says that this computer has no key yet. */
async function tapBox(host) {
  if (!/[a-z]/i.test(host) || !host.includes('.')) return null;
  const url = `https://${host.toLowerCase()}`, known = store.boxes().find((b) => tap(b) === url);
  if (known) return known;
  try {
    const r = await net.fetch(url + '/api/v1/desktop/hello', { redirect: 'manual', signal: AbortSignal.timeout(9000) }), w = await r.json();
    if (!(r.status === 401 && /key of this box/.test(w.error || '')) && w.app !== 'easyhotspot') return null;
  } catch { return null; }
  return store.put({ id: crypto.randomUUID(), host: host.toLowerCase(), scheme: 'https', name: host, only: true, away: { url, cookie: '__Host-ehs_door' }, open: true });
}

/** Does it answer through TapTap, with this computer's key? */
async function through(b) {
  try {
    const r = await room(b).fetch(tap(b) + '/api/v1/desktop/hello', { credentials: 'include', signal: AbortSignal.timeout(9000) });
    if (r.status === 401) return true;                       // its door: the page there gives a new key
    const w = await r.json();
    if (w.app !== 'easyhotspot' || (b.aid && w.aid !== b.aid)) return false;
    if (!b.aid && w.aid) { if (w.fp) store.setPin(w.fp, w.aid); store.put({ id: b.id, aid: w.aid, name: w.name || b.name }); }
    return true;
  } catch { return false; }
}

/** The sign-in goes along to the other address of the same box. */
async function carry(b, from, to) {
  if (from === to) return;
  const s = room(b);
  for (const c of await s.cookies.get({ url: from + '/' })) if (!c.name.startsWith('__Host-')) await s.cookies.set({ url: to + '/', name: c.name, value: c.value, path: '/', httpOnly: c.httpOnly, secure: to.startsWith('https'), expirationDate: c.expirationDate, sameSite: c.sameSite }).catch(() => {});
}

/** Signed in at the box: this computer gets its own key for the way through TapTap, and a new one before the old one ends. */
async function key(b) {
  if (Date.now() - (keyed.get(b.id) || 0) < 6 * 36e5) return;
  const s = room(b), at = lan(b), [c] = await s.cookies.get({ url: at + '/', name: 'ehs_csrf' }), [old] = tap(b) ? await s.cookies.get({ url: tap(b) + '/', name: b.away.cookie }) : [];
  if (!c) return;
  const r = await s.fetch(at + '/api/v1/desktop/away', { method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': c.value, Referer: at + '/', Origin: at }, body: new URLSearchParams({ name: PC, have: old ? old.value : '' }).toString(), signal: AbortSignal.timeout(20000) });
  if (!r.ok) return;                                         // not signed in yet, or a box without this update
  const d = await r.json(); keyed.set(b.id, Date.now());
  if (!d.url || !/^https:\/\//.test(d.url)) { store.put({ id: b.id, away: null, why: d.why || 'closed' }); return; }
  const url = new URL(d.url).origin;
  await s.cookies.set({ url: url + '/', name: d.cookie, value: d.key, path: '/', secure: true, httpOnly: true, sameSite: 'lax', expirationDate: Date.parse(d.until) / 1000 });
  b = store.put({ id: b.id, why: '', away: { url, cookie: d.cookie, until: d.until } });
  await carry(b, at, url);
}

/** Press a box: who is there, is it the same one as last time, and then its page. */
async function openBox({ id = '', host = '' }) {
  const old = (id && store.box(id)) || null;
  host = String(host || (old && old.host) || '').trim().replace(/^https?:\/\//i, '').replace(/[/:].*$/, '');
  if (!/^[A-Za-z0-9.-]+$/.test(host)) throw new Error('Type the address of the box, for example 192.168.1.10');
  const far = old && old.only ? old : await tapBox(host);
  if (far) { const b = store.put({ id: far.id, open: true, line: 'away' }); lines.delete(b.id); room(b); up.set(b.id, true); return { box: view(b), fresh: false }; }
  let who = null;
  try { who = await hello(host, 4000); } catch { /* port 80 may be closed: HTTPS is asked next */ }
  const known = old || store.find({ aid: who && who.aid, host });
  const pin = store.pin((known && known.aid) || (who && who.aid), known && known.host === host ? host : '') || (who && who.fp) || '';
  let m;
  try { m = await meet(host, { pin, https: !who || who.https, timeout: 20000 }); } catch (e) {
    if (known && tap(known) && e.code !== 'PIN_MISMATCH' && await through(known)) { const b = store.put({ id: known.id, open: true, line: 'away' }); lines.delete(b.id); room(b); up.set(b.id, true); return { box: view(b), fresh: false }; }
    if (e.code === 'PIN_MISMATCH') return { changed: true, id: known && known.id, host, name: (known && known.name) || (who && who.name) || host };
    throw new Error(/EasyHotSpot|update/.test(e.message) ? e.message : `Nothing answers at ${host}. Is the box on, and are you on its network?`);
  }
  if (known && known.aid && m.who.aid && known.aid !== m.who.aid && id) return { changed: true, id: known.id, host, name: known.name || host };
  const b = store.put({ ...(known ? { id: known.id } : {}), host, scheme: m.scheme, aid: m.who.aid || (known && known.aid) || '', name: m.who.name || host, version: m.who.version || '', open: true, line: 'near', only: false });
  lines.delete(b.id);
  store.setPin(m.fp, b.aid, host);
  room(b);
  up.set(b.id, true);
  return { box: view(b), fresh: m.who.new === true };
}

/** The box answers from another address (a new lease): the same certificate must be there, then its sign-in moves along. */
async function moved(b, host) {
  const pin = store.pin(b.aid);
  if (!pin || b.moving) return;
  b.moving = true;
  try {
    const m = await meet(host, { pin, timeout: 5000 });
    if (m.who.aid !== b.aid) return;
    await carry(b, base(b), `https://${host}`);
    store.setPin(pin, host);
    const b2 = store.put({ id: b.id, host, scheme: 'https', only: false, line: 'near' }); lines.delete(b.id); send('moved', view(b2));
  } catch { /* somebody else, or not ready: the old address stays */ } finally { delete b.moving; }
}

async function shut(id) {
  const b = store.box(id);
  if (!b) return;
  const s = room(b), [door] = b.only ? await s.cookies.get({ url: tap(b) + '/', name: b.away.cookie }) : [];
  await s.clearStorageData({ storages: ['cookies'] }).catch(() => {});
  if (door) await s.cookies.set({ url: tap(b) + '/', name: door.name, value: door.value, path: '/', secure: true, httpOnly: true, sameSite: 'lax', expirationDate: door.expirationDate }).catch(() => {});
  keyed.delete(id);
  store.put({ id, open: false, ...(b.only ? {} : { away: null }) });
}

// ------------------------------------------------------------------ the window
function createWindow() {
  const w = store.settings().window || {}, there = w.x !== undefined && screen.getAllDisplays().some((d) => w.x >= d.bounds.x - 20 && w.y >= d.bounds.y - 20 && w.x < d.bounds.x + d.bounds.width - 100 && w.y < d.bounds.y + d.bounds.height - 60);
  win = new BrowserWindow({ width: w.width || 1320, height: w.height || 840, ...(there ? { x: w.x, y: w.y } : {}), minWidth: 720, minHeight: 520, title: 'EHS Connect', backgroundColor: '#071a12', autoHideMenuBar: true,
    icon: path.join(__dirname, '..', 'renderer', 'icon.png'), webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true, webviewTag: true } });
  if (w.max) win.maximize();
  win.webContents.on('will-navigate', (e) => e.preventDefault());
  win.loadFile(path.join(__dirname, '..', 'renderer', 'index.html'));
  win.on('close', () => store.setSettings({ window: { ...win.getNormalBounds(), max: win.isMaximized() } }));
  win.on('closed', () => { win = null; });
}

const KEYS = (i) => i.type === 'keyDown' && i.control && !i.alt && (i.key === 'Tab' ? (i.shift ? 'before' : 'next') : /^[1-9]$/.test(i.key) && !i.shift ? 'n' + i.key : i.key.toLowerCase() === 't' && !i.shift ? 'find' : '');
app.on('web-contents-created', (_e, wc) => {
  wc.on('will-attach-webview', (ev, prefs, params) => {
    delete prefs.preload;
    Object.assign(prefs, { nodeIntegration: false, nodeIntegrationInSubFrames: false, sandbox: true, webSecurity: true, contextIsolation: true, allowRunningInsecureContent: false });
    const b = store.open().find((x) => part(x) === params.partition);             // only a box that is open, only from its address
    if (!b || !(params.src || '').startsWith(base(b) + '/')) ev.preventDefault();
  });
  // a page of the box that opens a second window stays in the app, signed in; everything else goes to the browser
  wc.setWindowOpenHandler(({ url }) => {
    const h = hostOf(url), own = url === 'about:blank' || (h && h === hostOf(wc.getURL()));
    if (own && wc !== (win && win.webContents)) return { action: 'allow', overrideBrowserWindowOptions: { width: 1180, height: 780, autoHideMenuBar: true, backgroundColor: '#ffffff', icon: path.join(__dirname, '..', 'renderer', 'icon.png'), webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false } } };
    if (/^(https?|mailto|tel):/.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  wc.on('before-input-event', (e, i) => { const k = KEYS(i); if (k) { e.preventDefault(); send('key', k); } });
});

// a box signs its certificate itself: it is good only when it is the one this box always had
app.on('certificate-error', (e, _wc, url, _err, cert, done) => {
  const pin = store.pin(hostOf(url)), ok = !!pin && fpOf(cert) === pin;
  if (ok) e.preventDefault();
  done(ok);
});

// ------------------------------------------------------------------ with the computer
const AUTO = () => path.join(app.getPath('appData'), 'autostart', 'ehs-connect.desktop');
function starts(v) {
  // the portable program unpacks itself somewhere else each time: Windows must start the file you keep
  const me = { path: process.env.PORTABLE_EXECUTABLE_FILE || process.execPath, args: [] };
  if (process.platform !== 'linux') { if (v !== undefined) app.setLoginItemSettings({ openAtLogin: v, ...me }); return app.getLoginItemSettings(me).openAtLogin; }
  if (v === true) {
    fs.mkdirSync(path.dirname(AUTO()), { recursive: true });
    fs.writeFileSync(AUTO(), `[Desktop Entry]\nType=Application\nName=EHS Connect\nExec="${process.env.APPIMAGE || process.execPath}"\nX-GNOME-Autostart-enabled=true\n`);
  } else if (v === false) fs.rmSync(AUTO(), { force: true });
  return fs.existsSync(AUTO());
}

// ------------------------------------------------------------------ what the window may ask
function registerIpc() {
  const on = (ch, f) => ipcMain.handle(ch, (e, a) => { if (!win || e.sender !== win.webContents) throw new Error('Not from here.'); return f(a); });
  on('near', () => disc.list());
  on('look', () => { disc.ask(); return disc.near(); });
  on('sweep', (range) => disc.sweep(range, { onProgress: (d, t) => send('sweep', { d, t }) }).then((f) => f.length));
  on('known', () => store.boxes().map(view));
  on('open', openBox);
  on('again', ({ id, host }) => { const b = id && store.box(id); store.forgetPin(host, ...(b ? [b.host, b.aid] : [])); if (b) store.put({ id, aid: '' }); return openBox({ id, host }); });
  on('shut', shut);
  on('forget', async (id) => { await shut(id); const b = store.box(id); if (b) await room(b).clearStorageData().catch(() => {}); store.remove(id); });
  on('order', (ids) => { ids.forEach((id, i) => store.box(id) && store.put({ id, order: i + 1 })); });
  on('settings', (s) => { const { starts: v, ...rest } = s || {}; if (Object.keys(rest).length) store.setSettings(rest); return { ...store.settings(), starts: starts(v), version: app.getVersion() }; });
  on('watch', watch);
  on('browser', (id) => { const b = store.box(id); if (b) shell.openExternal(base(b) + '/'); });
}

// every open or known box: is it there, on this network or through TapTap? Said only when it is sure (steady.js)
let watching = false;
async function watch() {
  if (watching) return; watching = true; let soon = false;
  try {
    await Promise.all(store.boxes().map(async (b) => {
      const s = line(b), was = up.get(b.id), from = base(b); let seen = 'off', hard = !!b.only, w = null;
      if (!b.only) try { w = await hello(b.host, 7000); if (!b.aid || !w.aid || w.aid === b.aid) seen = 'near'; else w = null; } catch (e) { hard = isHard(e); }
      if (seen === 'off' && b.open && tap(b) && await through(b)) seen = 'away';
      const next = s.next(seen, hard); if (s.unsure) soon = true; b = store.box(b.id); if (!b) return;
      if (w && w.name && (w.name !== b.name || w.version !== b.version)) b = store.put({ id: b.id, name: w.name, version: w.version });
      const now = next !== 'off'; up.set(b.id, now);
      if (now && b.open && (b.line || 'near') !== next) {
        if (next === 'near' && powerMonitor.getSystemIdleTime() < 20 && webContents.getFocusedWebContents() && webContents.getFocusedWebContents().session === room(b)) return;      // somebody writes there now: home can wait
        const x = { ...b, line: next }; await carry(b, from, base(x)); send('moved', view(store.put({ id: b.id, line: next })));
      }
      if (now && next === 'near' && b.open) key(b).catch(() => {});
      if (was !== undefined && was !== now && b.open && store.settings().tell !== false && Notification.isSupported()) new Notification({ title: now ? `${b.name} is back` : `${b.name} does not answer`, body: now ? 'Everything goes on.' : 'I keep looking, and tell you when it is back.' }).show();
    }));
    send('up', Object.fromEntries(store.boxes().map((b) => [b.id, { online: up.get(b.id), name: b.name, line: b.line || 'near' }])));
  } finally { watching = false; }
  if (soon) setTimeout(watch, 3000);
}

app.whenReady().then(() => {
  store = new Store(app.getPath('userData'));
  Menu.setApplicationMenu(Menu.buildFromTemplate([{ label: 'App', submenu: [{ role: 'quit' }] }, { role: 'editMenu' },
    { label: 'View', submenu: [{ role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { role: 'togglefullscreen' }, { role: 'toggleDevTools' }] }]));
  store.open().forEach(room);
  registerIpc();
  createWindow();
  disc.on('box', (w) => { send('box', w); const b = w.aid && store.boxes().find((x) => x.aid === w.aid); if (b && b.host !== w.from && (up.get(b.id) === false || b.line === 'away')) moved(b, w.from); });
  disc.on('error', () => disc.near());                    // the port is taken: knock instead
  disc.start();
  setTimeout(() => { if (!disc.list().length) disc.near(); }, 3000);
  watch();
  setInterval(watch, 15000);
  powerMonitor.on('resume', () => watch());
});
app.on('window-all-closed', () => { disc.stop(); app.quit(); });
