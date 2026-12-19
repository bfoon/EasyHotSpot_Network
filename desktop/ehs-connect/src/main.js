// EHS Connect — the main process: windows, discovery, sign-in, pinned certificates, saved boxes, status watch.
'use strict';
const { app, BrowserWindow, ipcMain, shell, safeStorage, Notification, Menu, nativeTheme } = require('electron');
const path = require('path');
const { Discovery, localNetworks, hello } = require('./discovery');
const { login, fpOf } = require('./boxapi');
const { Store } = require('./store');

let win = null;
let store = null;
const disc = new Discovery();
const status = new Map();          // key → {online, uptime, version, at}

if (!app.requestSingleInstanceLock()) app.quit();
app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });

const crypt = {
  available: () => { try { return safeStorage.isEncryptionAvailable(); } catch { return false; } },
  encrypt: (s) => safeStorage.encryptString(s).toString('base64'),
  decrypt: (b) => safeStorage.decryptString(Buffer.from(b, 'base64')),
};

function send(ch, data) { if (win && !win.isDestroyed()) win.webContents.send(ch, data); }

function boxHosts() {
  // every address a box is known by (discovered or saved) → its pin key
  const map = new Map();
  for (const b of disc.list()) {
    map.set(b.from, b.aid || b.from);
    for (const a of b.addrs || []) map.set(a.ip, b.aid || a.ip);
  }
  for (const b of store.boxes()) map.set(b.host, b.key);
  return map;
}

function pinFor(host) {
  const k = boxHosts().get(host);
  return store.pin(host) || (k ? store.pin(k) : '');
}

function createWindow() {
  win = new BrowserWindow({
    width: 1360, height: 860, minWidth: 980, minHeight: 620, title: 'EHS Connect',
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#0f1714' : '#f4f7f5',
    icon: path.join(__dirname, '..', 'build', 'icon.png'),
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false,
                      sandbox: true, webviewTag: true },
  });
  win.webContents.on('will-navigate', event => event.preventDefault());
  win.loadFile(path.join(__dirname, '..', 'renderer', 'index.html'));
  win.on('closed', () => { win = null; });
}

// a box's own pages inside the app: only http(s) to the box, no node, no popups but to the outside browser
app.on('web-contents-created', (_e, contents) => {
  contents.on('will-attach-webview', (_ev, webPreferences, params) => {
    delete webPreferences.preload;
    webPreferences.nodeIntegration = false;
    webPreferences.sandbox = true;
    webPreferences.webSecurity = true;
    webPreferences.contextIsolation = true;
    if (!/^https?:\/\//.test(params.src || '')) _ev.preventDefault();
  });
  contents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
});

// the box's own certificate: accepted only when it is the pinned one
app.on('certificate-error', (event, _wc, url, _err, certificate, callback) => {
  let host = '';
  try { host = new URL(url).hostname; } catch { /* */ }
  const pin = pinFor(host);
  if (pin && fpOf(certificate) === pin) { event.preventDefault(); callback(true); return; }
  callback(false);
});

function registerIpc() {
  ipcMain.handle('discovery:list', () => disc.list());
  ipcMain.handle('discovery:ask', () => { disc.ask(); return true; });
  ipcMain.handle('discovery:sweep', async (_e, range) => {
    const found = await disc.sweep(range, { onProgress: (d, t) => send('sweep:progress', { done: d, total: t }) });
    const s = store.settings();
    const ranges = [range, ...(s.ranges || []).filter((r) => r !== range)].slice(0, 8);
    store.setSettings({ ranges });
    return found;
  });
  ipcMain.handle('net:local', () => localNetworks());
  ipcMain.handle('settings:get', () => store.settings());
  ipcMain.handle('settings:set', (_e, s) => { store.setSettings(s); return store.settings(); });

  ipcMain.handle('boxes:list', () => store.boxes().map((b) => ({ ...store.publicBox(b), status: status.get(b.key) || null })));
  ipcMain.handle('boxes:save', (_e, rec) => store.upsert(rec));
  ipcMain.handle('boxes:remove', (_e, key) => { store.remove(key); return true; });
  ipcMain.handle('boxes:password', (_e, key) => store.password(key));

  ipcMain.handle('connect', async (_e, req) => {
    const host = String(req.host || '').trim();
    if (!host) throw new Error('Type the box address.');
    const seen = disc.list().find((b) => b.from === host || (b.addrs || []).some((a) => a.ip === host));
    const k = (seen && seen.aid) || req.key || host;
    let pin = store.pin(host) || store.pin(k);
    const announced = seen && seen.fp;
    if (!pin && announced) pin = announced;               // first use: what the box itself announced
    const password = req.password || (req.key ? store.password(req.key) : '');
    const r = await login(host, req.username, password, { pin, allowHttp: false });
    if (r.fp) { store.setPin(host, r.fp); if (r.box && r.box.aid) store.setPin(r.box.aid, r.fp); }
    const rec = {
      host, aid: (r.box && r.box.aid) || '', name: req.name || (r.box && r.box.name) || host,
      username: req.username, group: req.group || '', lastConnected: new Date().toISOString(),
      version: (r.box && r.box.version) || '',
    };
    if (req.remember) rec.password = password; else if (req.remember === false) rec.password = '';
    const saved = store.upsert(rec);
    const base = `${r.scheme}://${host}`;
    return { url: `${base}${r.enter}?next=${encodeURIComponent(req.next || '/')}`, base, scheme: r.scheme,
             partition: `persist:ehs-${(saved.key || host).replace(/[^A-Za-z0-9_.-]/g, '_')}`,
             box: saved, user: r.user, fp: r.fp };
  });

  ipcMain.handle('trust:new', (_e, { host, key }) => { store.forgetPin(host); if (key) store.forgetPin(key); return true; });
  ipcMain.handle('open:external', (_e, url) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return true;
  });
  ipcMain.handle('app:info', () => ({ version: app.getVersion(), platform: process.platform,
                                       secure: crypt.available() }));
}

// saved boxes: up or down, every 30 s; a box that goes away (or comes back) is announced
async function watch() {
  for (const b of store.boxes()) {
    const before = status.get(b.key);
    let now;
    try {
      const h = await hello(b.host, 2500);
      now = { online: true, uptime: h.uptime, version: h.version, at: Date.now() };
    } catch { now = { online: false, at: Date.now() }; }
    status.set(b.key, now);
    if (before && before.online !== now.online && Notification.isSupported()) {
      new Notification({ title: `${b.name || b.host} is ${now.online ? 'back online' : 'not answering'}`,
                         body: `${b.host}${b.group ? ' · ' + b.group : ''}` }).show();
    }
  }
  send('status', Object.fromEntries(status));
}

app.whenReady().then(() => {
  store = new Store(app.getPath('userData'), crypt);
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: 'File', submenu: [{ role: 'quit' }] },
    { label: 'View', submenu: [{ role: 'reload' }, { role: 'toggleDevTools' }, { type: 'separator' },
                               { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, { role: 'togglefullscreen' }] },
    { label: 'Help', submenu: [{ label: 'EasyHotSpot on GitHub', click: () => shell.openExternal('https://github.com/bfoon/EasyHotSpot_Network') }] },
  ]));
  registerIpc();
  createWindow();
  disc.on('box', (b) => send('discovery:box', b));
  disc.on('error', (e) => send('discovery:error', String(e.message || e)));
  disc.start();
  watch();
  setInterval(watch, 30000);
});

app.on('window-all-closed', () => { disc.stop(); app.quit(); });
