'use strict';
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), os = require('os'), path = require('path');
const { Sync } = require('../src/sync'), { Local } = require('../src/local'), { Kit } = require('../src/kit');
const ID = 'fb58bc0d-44ab-4125-aec3-08651a7813bb', O = 'https://192.168.1.5';
function desk() {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'ehs-local-')), root = path.join(d, 'files'), s = new Sync({ root, state: path.join(d, 's.json'), remote: {}, trash: () => {}, ask: () => {} }), opened = []; fs.mkdirSync(path.join(root, 'My files'), { recursive: true });
  s.base.dirs.me = { parent: '', name: 'My files', rel: 'My files' }; const w = (n, t) => fs.writeFileSync(path.join(root, 'My files', n), t); w('A <b>.ehdoc'.replace(/[<>]/g, '_'), '{"html":"</script><p>x</p>"}'); w('film.mp4', '0123456789'); w('run.bat', 'x'); w('p.svg', '<svg onload="x()"/>');
  s.base.files[ID] = { dir: 'me', name: 'A _b_.ehdoc', rel: 'My files/A _b_.ehdoc', ver: 4, sha: 'aa', size: 1, mtime: 1 };
  const kit = new Kit(path.join(d, 'kit')); kit.x.pages['/files/apps/shell/doc/'] = '<html><head><title>Untitled · Docs</title></head><input id="oxName" value="Untitled"><script id="oxBoot" type="application/json">{"me":{"id":1}}</script></html>'; kit.x.new = { doc: { blank: { content: { html: '' }, name: 'Untitled document' } } }; kit.x.data = { me: { name: 'Awa' }, apps: [{ key: 'docs' }, { key: 'chat' }], space: {} };
  const L = new Local({ sync: s, kit, act: { open: async (p, runs) => { opened.push([path.basename(p), runs]); return ''; }, trash: async (p) => fs.rmSync(p) } });
  const ask = async (u, o = {}) => { const r = await L.handle(new Request(O + u, { ...o, headers: { ...(o.json ? { 'Content-Type': 'application/json', 'X-Requested-With': 'fetch' } : {}), ...o.headers }, ...(o.json ? { method: 'POST', body: JSON.stringify(o.json) } : {}) })); return r; };
  return { root, s, L, ask, opened, list: async () => (await (await ask('/_ehs/list?d=My%20files')).json()).files };
}
test('an editor opens with the file from this computer, and nothing in it can break out', async () => {
  const d = desk(), t = await (await d.ask(`/files/office/doc/${ID}/`)).text(); assert.ok(t.includes('A _b_ · Docs')); assert.equal(t.split('</script>').length, 2); assert.equal(JSON.parse(/json">(.*?)<\/script>/.exec(t)[1]).content.html, '</script><p>x</p>');
});
test('saved into the folder, with the content the page stood on; a new name; a new file', async () => {
  const d = desk(); let r = await (await d.ask(`/files/office/api/${ID}/`, { json: { content: { html: 'n' }, rev: 4, name: 'Letter' }, headers: { 'X-EHS-Sha': 'bb' } })).json(); assert.equal(r.ok, true); assert.equal(r.file.name, 'Letter.ehdoc');
  assert.equal(fs.readFileSync(path.join(d.root, 'My files', 'Letter.ehdoc'), 'utf8'), '{"html":"n"}'); assert.equal(d.s.base.files[ID].from, 'bb'); assert.equal(d.s.relOf(ID), 'My files/Letter.ehdoc');
  r = await d.ask('/files/office/api/new/', { method: 'POST', body: 'kind=doc&template=blank' }); assert.equal(r.status, 303); assert.match(r.headers.get('location'), /^\/files\/office\/doc\/local-/);
  r = await (await d.ask('/files/office/api/new/', { json: { kind: 'doc', name: '../../x', dir: '../..' } })).json(); assert.ok(d.s.relOf(r.file.id).startsWith('My files/')); assert.ok(!fs.existsSync(path.join(d.root, '..', '..', 'x.ehdoc')));
});
test('its newest version was on its way when the line broke: the page can still save', async () => { const d = desk(); fs.rmSync(path.join(d.root, 'My files', 'A _b_.ehdoc')); assert.equal((await d.ask(`/files/office/api/${ID}/`, { json: { content: { html: 'n' } } })).status, 200); assert.ok(fs.existsSync(path.join(d.root, 'My files', 'A _b_.ehdoc'))); });
test('a part of a film; a picture that wants to run something; a program is only shown', async () => {
  const d = desk(), l = await d.list(), id = (n) => l.find((f) => f.full === n).id; let r = await d.ask(`/api/v1/files/files/${id('film.mp4')}/content?inline=1`, { headers: { Range: 'bytes=2-4' } }); assert.equal(r.status, 206); assert.equal(await r.text(), '234'); assert.equal(r.headers.get('content-range'), 'bytes 2-4/10');
  r = await d.ask(`/api/v1/files/files/${id('p.svg')}/content?inline=1`); assert.match(r.headers.get('content-security-policy'), /^sandbox/); await d.ask('/_ehs/open', { json: { id: id('run.bat') } }); assert.deepEqual(d.opened, [['run.bat', true]]);
});
test('a folder one may only read', async () => { const d = desk(); d.s.base.ro = { me: 1 }; assert.equal((await d.ask(`/files/office/api/${ID}/`, { json: { content: {} } })).status, 403); assert.equal((await d.ask('/_ehs/mkdir', { json: { dir: 'My files', name: 'x' } })).status, 403); });
test('nothing leaves the folder, and only our own page may ask', async () => { const d = desk(); assert.equal(d.L.clean('../../etc/./x'), 'etc/x'); assert.equal((await d.ask('/_ehs/trash', { method: 'POST', body: '{}' })).status, 405); });
test('what needs the box says so', async () => {
  const d = desk(), h = await d.L.home(); assert.deepEqual(h.apps.map((a) => a.off), [false, true]); assert.equal((await d.ask('/files/chat/api/x', { json: {} })).status, 503); assert.match(await (await d.ask('/files/chat/', { headers: { Accept: 'text/html' } })).text(), /needs the box/);
  const e = new Local({ sync: null, kit: { static: () => null } }); assert.equal((await e.handle(new Request(O + '/files/apps/data/'))).status, 503);
});
test('the kit is taken whole, or not at all', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ehs-kit-')), k = new Kit(dir), page = '<script id="suiteBoot" type="application/json">{}</script>'; let broke = false, asked = [];
  const get = async (p) => { asked.push(p); if (p === '/files/apps/kit/') return { pages: ['/files/apps/'], static: [['/static/a.js', broke ? '2' : '1'], ['/static/b.css', '1']], new: {} }; if (p === '/files/apps/') return page; if (broke) throw new Error('line'); return Buffer.from('x'); };
  await k.update(get); assert.equal(await k.static('/static/a.js?v=9').text(), 'x'); asked = []; await k.update(get); assert.ok(!asked.includes('/static/a.js')); broke = true; await assert.rejects(k.update(get)); assert.equal(new Kit(dir).x.static['/static/a.js'], '1'); assert.equal(k.static('/static/no.js'), null);
});
