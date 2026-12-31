'use strict';
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), os = require('os'), path = require('path');
const { Folder, Offline, sha, wrong } = require('../src/folder');
const B64 = (b) => Buffer.from(b).toString('base64'), T = (...l) => l.join('\n') + '\n';

/** The desk in the box, as apps/ide/desk.py answers. cut: how often the line breaks, before or after the box did it. */
class Box {
  constructor(files = {}) { this.files = new Map(Object.entries(files).map(([p, t]) => [p, Buffer.from(t)])); this.head = new Map(this.files); this.log = []; this.cut = () => false; this.branch = 'main'; this.protected = false; }
  gate() { if (this.cut()) throw new Offline('line'); }
  remote() {
    const X = this, st = () => { const out = []; for (const p of new Set([...X.files.keys(), ...X.head.keys()])) { const a = X.files.get(p), h = X.head.get(p); if (a && !h) out.push({ path: p, s: '?', from: '' }); else if (!a) out.push({ path: p, s: 'D', from: '' }); else if (!a.equals(h)) out.push({ path: p, s: 'M', from: '' }); } return out; };
    return {
      have: async () => { X.gate(); const f = st(); return { files: Object.fromEntries([...X.files].map(([p, d]) => [p, [sha(d), d.length]])), large: [], light: true, main: 'main', git: { branch: X.branch, files: f, protected: X.protected, light: true }, texts: Object.fromEntries(f.filter((x) => x.s !== '?').map((x) => [x.path, X.head.get(x.path).toString()])), log: [] }; },
      bring: async (ps) => { X.gate(); const some = ps.slice(0, 5); return { files: Object.fromEntries(some.map((p) => [p, X.files.has(p) ? B64(X.files.get(p)) : null])), left: ps.slice(5) }; },
      put: async (files, gone) => { X.gate(); const a = { done: {}, other: {}, bad: {} }, now = (p) => (X.files.has(p) ? sha(X.files.get(p)) : ''); for (const f of files) { const d = Buffer.from(f.data, 'base64'); if (now(f.path) !== f.base && now(f.path) !== sha(d)) a.other[f.path] = now(f.path); else { X.files.set(f.path, d); a.done[f.path] = sha(d); } } for (const g of gone) if (now(g.path) && now(g.path) !== g.base) a.other[g.path] = now(g.path); else { X.files.delete(g.path); a.done[g.path] = ''; } X.gate(); return a; },
      commit: async (m, ps) => { X.gate(); if (X.protected) throw new Error('“main” is protected.'); for (const p of ps) X.files.has(p) ? X.head.set(p, X.files.get(p)) : X.head.delete(p); X.log.push(m); X.gate(); }, ui: async () => {},
    };
  }
  look() { return Object.fromEntries([...this.files].sort(([a], [b]) => (a < b ? -1 : 1)).map(([p, d]) => [p, d.toString()])); }
}
function pc(box, name = 'One', opt = {}) {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'ehs-code-')), root = path.join(d, 'shop'), said = [];
  const f = new Folder({ name: 'shop', root, state: path.join(d, 'state'), remote: box.remote(), pc: name, trash: async (x) => fs.rmSync(x, { recursive: true }), ask: async () => (opt.ask === undefined ? true : opt.ask), on: (k, x) => said.push([k, x]) });
  return { f, root, said, write: (p, t) => { fs.mkdirSync(path.dirname(path.join(root, p)), { recursive: true }); fs.writeFileSync(path.join(root, p), t); }, rm: (p) => fs.rmSync(path.join(root, p)), read: (p) => fs.readFileSync(path.join(root, p), 'utf8'),
    look: async () => Object.fromEntries(await Promise.all([...(await f.scan()).files.keys()].sort().map(async (p) => [p, (await f.read(p)).toString()]))), go: async () => { for (let i = 0; i < 8; i++) { f.again = false; if (await f.run()) return; } } };
}

test('there and back: new, changed, deleted; what tools make stays here', async () => {
  const B = new Box({ 'a.py': 'a\n', 'web/x.css': 'x\n' }), p = pc(B); await p.go(); assert.deepEqual(await p.look(), B.look());
  p.write('a.py', 'b\n'); p.write('n/new.txt', 'n\n'); p.write('node_modules/m/i.js', '1'); p.write('.git/HEAD', 'x'); p.rm('web/x.css'); await p.go(); assert.deepEqual(B.look(), { 'a.py': 'b\n', 'n/new.txt': 'n\n' });
  B.files.set('a.py', Buffer.from('c\n')); B.files.delete('n/new.txt'); await p.go(); assert.deepEqual(await p.look(), { 'a.py': 'c\n' }); assert.ok(!fs.existsSync(path.join(p.root, 'n'))); assert.equal(await p.f.waits(), 0);
});
test('both changed the file: other lines go together, the same lines stay in two files', async () => {
  const B = new Box({ 'a.py': T('1', '2', '3', '4'), 'b.py': T('1') }), p = pc(B); await p.go(); p.write('a.py', T('mine', '2', '3', '4')); B.files.set('a.py', Buffer.from(T('1', '2', '3', 'theirs'))); p.write('b.py', T('mine')); B.files.set('b.py', Buffer.from(T('theirs')));
  await p.go(); assert.equal(p.read('a.py'), T('mine', '2', '3', 'theirs')); assert.equal(p.read('b.py'), T('theirs')); const c = Object.keys(B.look()).find((x) => /^b \(One .*\)\.py$/.test(x)); assert.equal(B.look()[c], T('mine')); assert.deepEqual(await p.look(), B.look()); assert.ok(p.said.some(([k]) => k === 'merged'));
});
test('the folder is gone: the box keeps everything. Very many deletions are asked about', async () => {
  const B = new Box(Object.fromEntries(Array.from({ length: 60 }, (_, i) => [`f${i}.py`, `${i}\n`]))), p = pc(B, 'One', { ask: false }); await p.go(); for (let i = 0; i < 50; i++) p.rm(`f${i}.py`); await p.go(); assert.equal(B.files.size, 60); assert.equal(Object.keys(await p.look()).length, 60);
  fs.rmSync(p.root, { recursive: true }); await assert.rejects(p.f.run(), /is not there/); assert.equal(B.files.size, 60);
});
test('commits without the box are made there one after the other, with the texts they had', async () => {
  const B = new Box({ 'a.py': 'a\n', 'b.py': 'b\n' }), p = pc(B); await p.go(); assert.deepEqual((await p.f.status()).files, []);
  await p.f.write('a.py', Buffer.from('a2\n'), sha('a\n')); await p.f.remove('b.py'); assert.deepEqual((await p.f.status()).files.map((x) => x.s + x.path), ['Ma.py', 'Db.py']); await p.f.commit('first', ['a.py', 'b.py']); assert.deepEqual((await p.f.status()).files, []);
  await p.f.write('a.py', Buffer.from('a3\n'), sha('a2\n')); await p.f.commit('second', ['a.py']); await p.f.write('a.py', Buffer.from('a4\n')); const states = []; const r = p.f.remote.commit; p.f.remote.commit = async (m, ps) => { states.push([m, B.look()['a.py']]); return r(m, ps); };
  await p.go(); assert.deepEqual(states, [['first', 'a2\n'], ['second', 'a3\n']]); assert.equal(B.look()['a.py'], 'a4\n'); assert.equal(B.head.get('a.py').toString(), 'a3\n'); assert.ok(!B.head.has('b.py')); assert.deepEqual((await p.f.status()).files.map((x) => x.s + x.path), ['Ma.py']);
});
test('a commit that no longer fits stays as a change, and is told', async () => {
  const B = new Box({ 'a.py': T('1', '2', '3') }), p = pc(B); await p.go(); await p.f.write('a.py', Buffer.from(T('mine', '2', '3'))); await p.f.commit('mine', ['a.py']); B.files.set('a.py', Buffer.from(T('1', '2', 'theirs'))); await p.go(); assert.deepEqual(B.log, []); assert.equal(B.look()['a.py'], T('mine', '2', 'theirs')); assert.match(p.f.s.notes[0].text, /not committed/);
  B.protected = true; await p.go(); await assert.rejects(p.f.commit('x', ['a.py']), /protected/);
});
test('the line broke after the box had it: no second commit, nothing twice', async () => {
  const B = new Box({ 'a.py': 'a\n' }), p = pc(B); await p.go(); await p.f.write('a.py', Buffer.from('b\n')); await p.f.commit('one', ['a.py']); let n = 0; const c = p.f.remote.commit; p.f.remote.commit = async (...a) => { await c(...a); if (!n++) throw new Offline('x'); }; await assert.rejects(p.f.run(), Offline); await p.go(); assert.deepEqual(B.log, ['one']); assert.equal(p.f.s.commits.length, 0);
});
test('an editor saves on top of what it read, and every version stays', async () => {
  const B = new Box({ 'a.py': 'a\n' }), p = pc(B); await p.go(); await p.f.write('a.py', Buffer.from('b\n'), sha('a\n')); await assert.rejects(p.f.write('a.py', Buffer.from('c\n'), sha('a\n')), (e) => e.changed && e.text === 'b\n'); assert.deepEqual(p.f.s.rows.map((r) => r.by), ['box', 'you']); assert.equal(p.f.kept(p.f.s.rows[0].sha).toString(), 'a\n');
});
test('names that lead out of the project, and names Windows does not know', async () => {
  const B = new Box({ '../evil.txt': 'x', 'ok.txt': 'x', 'a/.git/config': 'x' }), p = pc(B); await p.go(); assert.ok(!fs.existsSync(path.join(p.root, '..', 'evil.txt'))); assert.deepEqual(Object.keys(await p.look()), ['ok.txt']);
  fs.mkdirSync(path.join(p.root, '..', 'out')); fs.symlinkSync('../out', path.join(p.root, 'link')); B.files.set('link/x.txt', Buffer.from('x')); await p.go(); assert.deepEqual(fs.readdirSync(path.join(p.root, '..', 'out')), []); await assert.rejects(p.f.write('link/y', Buffer.from('y')));
  for (const n of ['con.py', 'a:b', 'x.', 'a/nul']) assert.ok(wrong(n, true), n); assert.equal(wrong('con.py', false), ''); assert.ok(wrong('a/../b')); assert.equal(wrong('.github/x', true), '');
});
test('by chance: two computers, a box, and a bad line. In the end all are the same, and no line is lost', async () => {
  const rounds = +process.env.ROUNDS || 40;
  for (let seed = +process.env.SEED || 1; seed <= (+process.env.SEED || rounds); seed++) {
    let r = seed * 7919 + 1, n = 0; const rnd = (k) => (r = (r * 48271) % 2147483647) % k, B = new Box({ 'a.py': T('a1', 'a2', 'a3', 'a4', 'a5'), 'd/b.py': T('b1', 'b2', 'b3') }), P = [pc(B, 'One'), pc(B, 'Two')], all = new Set(), gone = new Set(); for (const p of P) await p.go(); const real = P.map((p) => p.f.remote);
    const NAMES = ['a.py', 'd/b.py', 'c.txt', 'd/e/f.js']; B.cut = () => rnd(9) === 0;
    for (let i = 0; i < 26; i++) {
      const who = rnd(3), side = who === 2 ? { has: (p) => B.files.has(p), get: (p) => B.files.get(p).toString(), set: (p, t) => B.files.set(p, Buffer.from(t)), del: (p) => B.files.delete(p) } : { has: (p) => fs.existsSync(path.join(P[who].root, p)), get: P[who].read, set: P[who].write, del: P[who].rm };
      const p = NAMES[rnd(4)], k = rnd(10), t = `s${seed}.${n++}`;
      if (k < 6) { const l = side.has(p) ? side.get(p).split('\n').slice(0, -1) : []; l.splice(rnd(l.length + 1), 0, t); side.set(p, T(...l)); all.add(t); } else if (k === 6 && side.has(p)) { side.get(p).split('\n').forEach((x) => gone.add(x)); side.del(p); } else if (k === 7 && side.has(p)) { const q = NAMES[rnd(4)]; if (!side.has(q)) { const x = side.get(p); side.del(p); side.set(q, x); } }
      if (who < 2 && rnd(4) === 0) try { const s = await P[who].f.status(); if (s.files.length) await P[who].f.commit(t, s.files.map((x) => x.path)); } catch { /* protected */ }
      if (rnd(3) === 0) await P[rnd(2)].f.run().catch((e) => assert.ok(e instanceof Offline, e.stack));
    }
    B.cut = () => false; for (let i = 0; i < 4; i++) for (const p of P) await p.go(); void real;
    const end = B.look(); for (const p of P) { assert.deepEqual(p.f.problems, {}, `seed ${seed}`); assert.deepEqual(await p.look(), end, `seed ${seed}: not the same`); assert.equal(await p.f.waits(), 0); }
    const have = new Set(Object.values(end).join('').split('\n')); for (const t of all) assert.ok(have.has(t) || gone.has(t), `seed ${seed}: ${t} is lost`);
  }
});
