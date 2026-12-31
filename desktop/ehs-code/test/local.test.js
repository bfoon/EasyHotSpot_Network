'use strict';
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), os = require('os'), path = require('path');
const { Local } = require('../src/local'), { Folder, Offline, sha } = require('../src/folder'), { Kit } = require('../src/kit');
const O = 'https://192.168.1.5', BOOT = { name: 'shop', ui: { a: 1 }, light: true, stream: { on: true }, scan: { tool: '', scripts: [] }, live: { apps: [1], others: [] }, site: '/ide/site/KEYKEYKEY~x~y/' };
async function made(files = {}) {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'ehs-loc-')), root = path.join(d, 'shop'); fs.mkdirSync(root); const kit = new Kit(path.join(d, 'kit'));
  kit.setPage('shop', `<html><script id="ideBoot" type="application/json">${JSON.stringify(BOOT)}</script></html>`); Object.assign(kit.x, { names: { py: '^\\s*(?:def|class)\\s+(?P<n>\\w+)' }, same: {} });
  const no = async () => { throw new Offline('away'); }, f = new Folder({ name: 'shop', root, state: path.join(d, 'state'), remote: { have: no, bring: no, put: no, commit: no, ui: no }, trash: async (x) => fs.rmSync(x, { recursive: true }), ask: async () => true });
  for (const [p, t] of Object.entries(files)) { fs.mkdirSync(path.dirname(path.join(root, p)), { recursive: true }); fs.writeFileSync(path.join(root, p), t); f.keep(Buffer.from(t)); f.s.files[p] = { sha: sha(t) }; } f.s.git = { branch: 'main', main: 'main', files: [] };
  const L = new Local({ kit, projects: new Map([['shop', f]]) }), go = async (p, body, h = {}) => { const r = await L.handle(new Request(O + p, body === undefined ? { headers: h } : { method: 'POST', body: JSON.stringify(body), headers: h })); return { status: r.status, h: r.headers, t: await r.text() }; };
  return { d, root, f, go, api: async (op, b) => { const r = await go(`/ide/shop/api/${op}/`, b); return { status: r.status, ...JSON.parse(r.t) }; } };
}

test('the editor opens, and knows that the box is away', async () => { const x = await made({ 'a.py': 'x' }), r = await x.go('/ide/shop/'); assert.equal(r.status, 200); const b = JSON.parse(/json">([\s\S]*?)<\/script>/.exec(r.t)[1]); assert.equal(b.offline, true); assert.deepEqual(b.live.apps, []); assert.equal((await x.go('/ide/other/', undefined, { accept: 'text/html' })).status, 200); assert.equal((await x.go('/ide/other/api/tree/')).status, 503); });
test('reading, writing, searching, a new file, another name, away with it', async () => {
  const x = await made({ 'a.py': 'def price(n):\n    return n\n', 'b.txt': 'price list\n' });
  const r = JSON.parse((await x.go('/ide/shop/api/file/?path=a.py')).t); assert.equal(r.text, 'def price(n):\n    return n\n'); const s = await x.api('save', { path: 'a.py', text: 'def cost(n):\n    return n\n', base: r.sha }); assert.equal(s.status, 200); assert.equal(fs.readFileSync(path.join(x.root, 'a.py'), 'utf8').slice(0, 8), 'def cost');
  const c = await x.api('save', { path: 'a.py', text: 'lost', base: r.sha }); assert.equal(c.status, 409); assert.equal(c.changed, true); assert.match(c.text, /cost/);
  assert.equal((await x.api('search', { q: 'price' })).n, 1); assert.equal((await x.api('search', { q: '(', regex: true })).status, 400); assert.equal((await x.api('new', { path: 'n/c.txt', text: 'c' })).status, 200); assert.equal((await x.api('new', { path: 'n/c.txt' })).status, 400);
  assert.equal((await x.api('move', { from: 'n/c.txt', to: 'm/d.txt' })).status, 200); assert.equal((await x.api('delete', { path: 'b.txt' })).status, 200); assert.deepEqual(Object.keys(JSON.parse((await x.go('/ide/shop/api/tree/')).t).files).sort(), ['a.py', 'm/d.txt']);
  const v = JSON.parse((await x.go('/ide/shop/api/versions/?path=a.py')).t).rows; assert.equal(v.length, 2); assert.equal((await x.api('restore', { id: v.at(-1).id })).status, 200); assert.match(fs.readFileSync(path.join(x.root, 'a.py'), 'utf8'), /price/);
});
test('never out of the project', async () => {
  const x = await made({ 'a.txt': 'a' }); fs.writeFileSync(path.join(x.d, 'out.txt'), 'private'); if (process.platform !== 'win32') { fs.symlinkSync(x.d, path.join(x.root, 'up')); fs.symlinkSync(path.join(x.d, 'out.txt'), path.join(x.root, 'l.txt')); }
  for (const p of ['../out.txt', '/etc/passwd', 'up/out.txt', '.git/config', 'a/../../out.txt', ...(process.platform === 'win32' ? ['..\\out.txt'] : [])]) { const r = await x.go(`/ide/shop/api/file/?path=${encodeURIComponent(p)}`); assert.ok(r.status >= 400, p); assert.ok(!r.t.includes('private'), p); assert.ok((await x.api('save', { path: p, text: 'x' })).status >= 400, p); }
  assert.equal(fs.readFileSync(path.join(x.d, 'out.txt'), 'utf8'), 'private');
});
test('a commit waits, Easy and what needs the box say so', async () => {
  const x = await made({ 'a.txt': 'a\n' }); fs.writeFileSync(path.join(x.root, 'a.txt'), 'b\n'); assert.equal((await x.api('commit', { message: '', paths: ['a.txt'] })).status, 400); assert.equal((await x.api('commit', { message: 'On the ferry', paths: ['a.txt'] })).status, 200);
  const g = JSON.parse((await x.go('/ide/shop/api/git/')).t); assert.equal(g.ahead, 1); assert.deepEqual(g.files, []); assert.equal(JSON.parse((await x.go('/ide/shop/api/log/')).t).commits[0].text, 'On the ferry'); for (const op of ['ask', 'start', 'term']) assert.equal((await x.api(op, {})).status, 503, op);
});
test('its pages are shut away, and its secrets are no pages', async () => {
  const x = await made({ 'index.html': '<!doctype html><html><head></head><body>Hi<script src="a.js"></script></body></html>', 'a.js': 'let a', '.env': 'PASS=1' }), at = '/ide/site/here~shop/'; const r = await x.go(at); assert.match(r.h.get('content-security-policy'), /^sandbox allow-scripts/); assert.ok(!/allow-same-origin/.test(r.h.get('content-security-policy'))); assert.match(r.t, /inspect\.js/);
  assert.equal((await x.go(at + 'a.js')).t, 'let a'); assert.equal((await x.go(at + '.env')).status, 404); assert.equal((await x.go(at + '..%2f..%2fout.txt')).status, 404); assert.equal((await x.go('/ide/site/KEYKEYKEY~x~y/')).status, 200);
});
