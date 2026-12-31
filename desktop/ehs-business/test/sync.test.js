'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { Sync, Offline, Conflict, sha, safe } = require('../src/sync');

/** A box in memory, with a bin and all versions, as the real one. */
class Box {
  constructor() { this.n = 0; this.dirs = new Map([['me', { parent: '', name: 'My files' }]]); this.files = new Map(); this.bin = []; this.all = []; this.away = false; this.edit = { me: true }; this.flaky = 0; this.rnd = Math.random; }
  id(k) { return `${k}${String(++this.n).padStart(4, '0')}`; }
  live(d) { for (let i = 0; d && i < 99; i++) { const x = this.dirs.get(d); if (!x) return false; if (!x.parent) return true; d = x.parent; } return false; }
  names(dir, not) { return new Set([...[...this.files].filter(([i, f]) => f.dir === dir && i !== not).map(([, f]) => f.name.toLowerCase()), ...[...this.dirs].filter(([i, d]) => d.parent === dir && i !== not).map(([, d]) => d.name.toLowerCase())]); }
  free(dir, name, not) { const t = this.names(dir, not); if (!t.has(name.toLowerCase())) return name; for (let i = 2; ; i++) { const n = name.replace(/(\.[^.]*)?$/, (e) => ` (${i})${e}`); if (!t.has(n.toLowerCase())) return n; } }
  put(dir, name, data) { const id = this.id('f'); this.files.set(id, { dir, name: this.free(dir, name), data, ver: 1 }); this.all.push(data); return id; }
  set(id, data) { const f = this.files.get(id); f.data = data; f.ver++; this.all.push(data); }
  del(id) { const f = this.files.get(id); if (f) { this.bin.push(f.data); this.files.delete(id); } }
  deldir(id) { for (const [i, f] of this.files) if (f.dir === id) this.del(i); for (const [i, d] of this.dirs) if (d.parent === id) this.deldir(i); this.dirs.delete(id); }
  gate() { if (this.away) throw new Offline(); if (this.flaky && this.rnd() < this.flaky) throw new Offline('flaky'); }
  remote() {
    const B = this, info = (id) => { const f = B.files.get(id); return { id, name: f.name, version: f.ver, dir: f.dir }; };
    return {
      tree: async () => { B.gate(); return { user: 'awa', spaces: [...B.dirs].filter(([, d]) => !d.parent).map(([id, d]) => ({ id, name: d.name, edit: B.edit[id] !== false })), folders: [...B.dirs].filter(([, d]) => d.parent).map(([id, d]) => [id, d.parent, d.name]), files: [...B.files].map(([id, f]) => [id, f.dir, f.name, f.ver, f.data.length, sha(f.data), String(f.ver)]) }; },
      download: async (id, to) => { B.gate(); const f = B.files.get(id); if (!f) throw new Error('gone'); fs.writeFileSync(to, f.data); return sha(f.data); },
      upload: async ({ folder, replace, was, name, path: p }) => { B.gate(); const data = fs.readFileSync(p); if (replace) { const f = B.files.get(replace); if (!f) throw new Error('gone'); if (was !== sha(f.data)) throw new Conflict(); B.set(replace, data); return info(replace); } if (!B.dirs.has(folder)) throw new Error('gone'); return info(B.put(folder, name, data)); },
      mkdir: async (parent, name) => { B.gate(); if (!B.dirs.has(parent)) throw new Error('gone'); const id = B.id('d'); B.dirs.set(id, { parent, name: B.free(parent, name) }); return { id, name: B.dirs.get(id).name }; },
      file: async (id, d) => { B.gate(); const f = B.files.get(id); if (!f) throw new Error('gone'); if (d.action === 'trash') { B.del(id); return null; } if (d.action === 'move') { f.dir = d.to; f.name = B.free(d.to, f.name, id); } if (d.action === 'rename') f.name = B.free(f.dir, d.name, id); return info(id); },
      folder: async (id, d) => { B.gate(); if (d.action === 'trash') B.deldir(id); else if (d.action === 'rename') B.dirs.get(id).name = d.name; else B.dirs.get(id).parent = d.to; return {}; },
      saveOffice: async (id, content, was) => { B.gate(); const f = B.files.get(id); if (was && was !== sha(f.data)) throw new Conflict(); B.set(id, Buffer.from(JSON.stringify({ ...content, clean: 1 }))); B.gate(); return { ...info(id), sha: sha(f.data) }; },
      newOffice: async (folder, name, content, made = () => {}) => { B.gate(); const id = B.put(folder, name, Buffer.from('{}')); made(typeof id === 'string' ? id : id.id); B.gate(); const f = B.files.get(typeof id === 'string' ? id : id.id); B.set(typeof id === 'string' ? id : id.id, Buffer.from(JSON.stringify({ ...content, clean: 1 }))); B.gate(); return { ...info(id), sha: sha(f.data) }; },
    };
  }
  look() { const at = (d) => { const x = this.dirs.get(d); return x.parent ? `${at(x.parent)}/${x.name}` : x.name; }; return Object.fromEntries([...this.files.values()].map((f) => [`${at(f.dir)}/${f.name}`, f.data.toString()]).sort()); }
}
function pc(box, name = 'PC', more = {}) {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'ehs-sync-')), root = path.join(d, 'files'), bin = [];
  const mk = () => new Sync({ root, state: path.join(d, 'state.json'), remote: box.remote(), trash: async (p) => { bin.push(fs.readFileSync(p)); fs.rmSync(p); }, ask: async () => true, pc: name, settle: 0, reserve: 0, ...more });
  const me = { root, bin, s: mk(), again() { this.s = mk(); }, p: (r) => path.join(root, r), read: (r) => fs.readFileSync(path.join(root, r), 'utf8'), has: (r) => fs.existsSync(path.join(root, r)), write(r, t) { fs.mkdirSync(path.dirname(this.p(r)), { recursive: true }); fs.writeFileSync(this.p(r), t); },
    look() { const o = {}; const w = (r) => { for (const e of fs.readdirSync(path.join(root, r), { withFileTypes: true })) { if (e.name.startsWith('.ehs')) continue; const q = r ? `${r}/${e.name}` : e.name; if (e.isDirectory()) w(q); else o[q] = fs.readFileSync(path.join(root, q), 'utf8'); } }; if (fs.existsSync(root)) w(''); return Object.fromEntries(Object.entries(o).sort()); } };
  return me;
}

test('both ways: new, changed, deleted, renamed', async () => {
  const B = new Box(), A = pc(B), f = B.put('me', 'a.txt', Buffer.from('one')); await A.s.run();
  assert.equal(A.read('My files/a.txt'), 'one');
  A.write('My files/a.txt', 'two, longer'); A.write('My files/Work/b.txt', 'new'); await A.s.run();
  assert.deepEqual(B.look(), { 'My files/Work/b.txt': 'new', 'My files/a.txt': 'two, longer' });
  fs.renameSync(A.p('My files/a.txt'), A.p('My files/Work/c.txt')); await A.s.run();
  assert.equal(B.files.get(f).name, 'c.txt');                                       // the same file, moved: its versions and shares stay
  B.files.get(f).name = 'd.txt'; await A.s.run(); assert.ok(A.has('My files/Work/d.txt') && !A.has('My files/Work/c.txt'));
  fs.rmSync(A.p('My files/Work/b.txt')); await A.s.run(); assert.equal(B.bin.toString(), 'new');
  B.del(f); await A.s.run(); assert.equal(A.bin.toString(), 'two, longer'); assert.deepEqual(A.look(), {});
});

test('changed on both sides: both stay', async () => {
  const B = new Box(), A = pc(B, "Awa's PC"), f = B.put('me', 'a.txt', Buffer.from('one')); await A.s.run();
  A.write('My files/a.txt', 'from here'); B.set(f, Buffer.from('from the box')); await A.s.run(); await A.s.run();
  const l = A.look(); assert.equal(l['My files/a.txt'], 'from the box'); assert.equal(Object.keys(l).length, 2); assert.ok(Object.entries(l).some(([k, v]) => /Awa's PC/.test(k) && v === 'from here')); assert.deepEqual(B.look(), l);
});

test('a change wins over a deletion', async () => {
  const B = new Box(), A = pc(B), f = B.put('me', 'a.txt', Buffer.from('one')), g = B.put('me', 'b.txt', Buffer.from('two')); await A.s.run();
  A.write('My files/a.txt', 'still needed'); B.del(f); fs.rmSync(A.p('My files/b.txt')); B.set(g, Buffer.from('also needed')); await A.s.run(); await A.s.run();
  assert.deepEqual(A.look(), { 'My files/a.txt': 'still needed', 'My files/b.txt': 'also needed' }); assert.deepEqual(B.look(), A.look());
});

test('the folder is gone, or empty of a main folder: nothing in the box is deleted', async () => {
  const B = new Box(), A = pc(B); for (let i = 0; i < 8; i++) B.put('me', `f${i}`, Buffer.from('x' + i)); await A.s.run();
  fs.rmSync(A.p('My files'), { recursive: true }); await A.s.run(); assert.equal(B.files.size, 8); assert.equal(Object.keys(A.look()).length, 8);
  fs.rmSync(A.root, { recursive: true }); assert.equal((await A.s.run()).gone, true); assert.equal(B.files.size, 8);
  A.again(); assert.equal((await A.s.run()).gone, true); assert.equal(B.files.size, 8);
});

test('many deletions are asked about', async () => {
  const B = new Box(); let say = null; const asked = []; const A = pc(B, 'PC', { ask: async (k, n) => { asked.push([k, n]); return say; } });
  for (let i = 0; i < 60; i++) B.put('me', `f${i}`, Buffer.from('x' + i)); await A.s.run();
  for (let i = 0; i < 40; i++) fs.rmSync(A.p(`My files/f${i}`)); await A.s.run(); assert.equal(B.files.size, 60); assert.deepEqual(asked, [['box', 40]]);
  say = false; await A.s.run(); assert.equal(Object.keys(A.look()).length, 60);
  for (const id of [...B.files.keys()].slice(0, 50)) B.del(id); await A.s.run(); await A.s.run(); assert.equal(B.files.size, 60);       // "no": they go back to the box
  for (const id of [...B.files.keys()].slice(0, 50)) B.del(id); say = true; await A.s.run(); assert.equal(Object.keys(A.look()).length, 10); assert.equal(A.bin.length, 50);
});

test('a renamed folder stays the same folder in the box', async () => {
  const B = new Box(), A = pc(B); B.dirs.set('d1', { parent: 'me', name: 'Old' }); B.dirs.set('d2', { parent: 'd1', name: 'In' }); const f = B.put('d2', 'a.txt', Buffer.from('one')), g = B.put('d1', 'b.txt', Buffer.from('two')); await A.s.run();
  fs.renameSync(A.p('My files/Old'), A.p('My files/New')); A.write('My files/New/b.txt', 'two, changed'); await A.s.run(); await A.s.run();
  assert.equal(B.dirs.get('d1').name, 'New'); assert.equal(B.dirs.size, 3); assert.equal(B.files.get(f).dir, 'd2'); assert.equal(B.files.get(g).data.toString(), 'two, changed'); assert.deepEqual(A.look(), B.look());
  B.dirs.get('d1').name = 'Newer'; await A.s.run(); A.again(); await A.s.run(); assert.deepEqual(fs.readdirSync(A.p('My files')), ['Newer']); assert.equal(B.dirs.size, 3);
});

test('read only folders keep what somebody wrote, and say so', async () => {
  const B = new Box(), A = pc(B); B.dirs.set('t', { parent: '', name: 'Team' }); B.edit.t = false; const f = B.put('t', 'rules.txt', Buffer.from('one')); await A.s.run();
  A.write('Team/rules.txt', 'mine'); A.write('Team/new.txt', 'x'); await A.s.run(); assert.equal(B.files.get(f).data.toString(), 'one'); assert.equal(Object.keys(A.s.problems).length, 2); assert.equal(A.read('Team/rules.txt'), 'mine');
  fs.rmSync(A.p('Team/rules.txt')); await A.s.run(); assert.equal(A.read('Team/rules.txt'), 'one'); assert.equal(B.files.size, 1);
});

test('office files go through the editor of the box, and pictures made without it get their number', async () => {
  const B = new Box(), A = pc(B); await A.s.run(); B.away = true; const born = []; A.s.on = (k, d) => k === 'born' && born.push(d);
  const pic = await A.s.create('My files/Pictures', 'p.png', Buffer.from('PNG')), doc = await A.s.create('My files', 'Letter.ehdoc', JSON.stringify({ html: `<img src="/files/${pic.id}/content">` }));
  await assert.rejects(A.s.run(), Offline); assert.equal(await A.s.waits(), 2); assert.ok(A.s.relOf(doc.id));
  B.away = false; await A.s.run(); await A.s.run(); const f = [...B.files].find(([, x]) => x.name === 'Letter.ehdoc'), p = [...B.files].find(([, x]) => x.name === 'p.png');
  assert.deepEqual(JSON.parse(f[1].data), { html: `<img src="/files/${p[0]}/content">`, clean: 1 }); assert.deepEqual(A.look(), B.look()); assert.equal(await A.s.waits(), 0);
  assert.deepEqual(born.map((x) => x.id).sort(), [f[0], p[0]].sort()); assert.equal(A.s.relOf(doc.id), 'My files/Letter.ehdoc');       // the old number still finds it
  const rel = A.s.relOf(f[0]); await A.s.write(rel, JSON.stringify({ html: 'edited' })); await A.s.rename(f[0], 'Letter 2.ehdoc'); await A.s.run(); await A.s.run();
  assert.equal(B.files.get(f[0]).name, 'Letter 2.ehdoc'); assert.match(B.files.get(f[0]).data.toString(), /edited/); assert.equal(B.bin.length, 0);
});

test('names other computers cannot have', () => { assert.equal(safe('a:b?.txt'), 'a_b_.txt'); assert.equal(safe('CON'), '_CON'); assert.equal(safe('x. '), 'x'); assert.equal(safe('~$x.docx'), '_~$x.docx'); });

test('chance: three hands, a bad line, and nothing is lost', async () => {
  const rounds = +process.env.ROUNDS || 60;
  for (let seed = +process.env.SEED || 1; seed <= (+process.env.SEED || rounds); seed++) {
    let x = seed * 7919; const rnd = () => { x = (x * 1103515245 + 12345) & 0x7fffffff; return x / 0x7fffffff; }, pick = (a) => a[Math.floor(rnd() * a.length)];
    const B = new Box(); B.rnd = rnd; const P = [pc(B, 'One'), pc(B, 'Two')], said = new Set(); let k = 0; for (const p of P) await p.s.run();
    const text = (ext) => { const t = ext === 'ehdoc' ? JSON.stringify({ n: `${seed}-${++k}` }) : `${seed}-${++k}` + 'x'.repeat(Math.floor(rnd() * 9)); said.add(ext === 'ehdoc' ? `${seed}-${k}"` : t); return t; };
    const gone = [];                                                                // what somebody overwrote or deleted himself, knowing it
    const run = async (p) => { try { await p.s.run(); } catch (e) { if (!(e instanceof Offline)) throw e; } };
    for (let i = 0; i < 45; i++) {
      B.flaky = rnd() < .3 ? .25 : 0; const who = Math.floor(rnd() * 3), what = rnd();
      if (who === 2) {
        const ids = [...B.files.keys()], id = pick(ids), dirs = [...B.dirs.keys()], ext = pick(['txt', 'txt', 'ehdoc']);
        if (what < .35 || !id) B.put(pick(dirs), `${pick('abcd')}.${ext}`, Buffer.from(text(ext))); else if (what < .6) { const f = B.files.get(id); gone.push(f.data.toString()); B.set(id, Buffer.from(text(f.name.endsWith('ehdoc') ? 'ehdoc' : 'txt'))); } else if (what < .72) { B.del(id); } else if (what < .84) { const f = B.files.get(id); f.name = B.free(f.dir, `${pick('abcd')}.${f.name.split('.').pop()}`, id); } else if (what < .93) { const d = B.id('d'), up = pick(dirs); B.dirs.set(d, { parent: up, name: B.free(up, pick(['K', 'L', 'M'])) }); } else { const d = pick(dirs); if (d !== 'me' && !B.names('me').has('z')) B.dirs.get(d).name = B.free(B.dirs.get(d).parent, pick(['K', 'L', 'M', 'N']), d); }
      } else {
        const p = P[who], l = p.look(), names = Object.keys(l), n = pick(names), dirs = ['My files', 'My files/K', 'My files/L', 'My files/K/M'], ext = pick(['txt', 'txt', 'ehdoc']);
        if (what < .3 || !n) { const to = `${pick(dirs)}/${pick('abcd')}.${ext}`; if (l[to] !== undefined) gone.push(l[to]); p.write(to, text(ext)); } else if (what < .55) { gone.push(l[n]); p.write(n, text(n.endsWith('ehdoc') ? 'ehdoc' : 'txt')); } else if (what < .68) { gone.push(l[n]); fs.rmSync(p.p(n)); } else if (what < .8) { const to = `${pick(dirs)}/${pick('abcd')}.${n.split('.').pop()}`; if (l[to] === undefined) { fs.mkdirSync(path.dirname(p.p(to)), { recursive: true }); fs.renameSync(p.p(n), p.p(to)); } } else if (what < .85) { const d = pick(['K', 'L']); if (p.has(`My files/${d}`) && !p.has('My files/Q')) fs.renameSync(p.p(`My files/${d}`), p.p('My files/Q')); } else if (what < .92) p.again(); else await run(p);
      }
      if (rnd() < .3) await run(pick(P));
    }
    B.flaky = 0; for (let i = 0; i < 8; i++) for (const p of P) await p.s.run();
    const want = B.look(), low = (o) => Object.fromEntries(Object.entries(o).map(([a, b]) => [a, b]));
    for (const p of P) { assert.deepEqual(p.s.problems, {}, `seed ${seed}`); assert.deepEqual(low(p.look()), low(want), `seed ${seed}: not the same`); }
    const kept = [...B.all, ...B.bin, ...P.flatMap((p) => p.bin)].map(String).join('\n') + '\n' + gone.join('\n');
    for (const t of said) assert.ok(kept.includes(t), `seed ${seed}: ${t} is lost`);
    for (const p of P) fs.rmSync(path.dirname(p.root), { recursive: true });
  }
});

test('written on top of a content that never came here: no second copy; on top of an older one: both stay', async () => {
  for (const same of [true, false]) {
    const B = new Box(), p = pc(B, 'One'); await p.s.run(); const root = [...B.dirs.keys()][0], id = B.put(root, 'a.ehdoc', Buffer.from('{"n":"1"}')); await p.s.run();
    const fid = typeof id === 'string' ? id : [...B.files.keys()][0]; B.set(fid, Buffer.from('{"n":"2"}'));                     // the page saved this in the box, and the line broke
    p.s.wrote(fid, require('../src/sync').sha(Buffer.from(same ? '{"n":"2"}' : '{"n":"x"}'))); p.write(p.s.base.files[fid].rel, '{"n":"3"}'); await p.s.run(); await p.s.run();
    const l = Object.values(B.look()); assert.equal(l.length, same ? 1 : 2); assert.ok(l.some((t) => t.includes('"3"'))); if (!same) assert.ok(l.some((t) => t.includes('"2"')));
  }
});
