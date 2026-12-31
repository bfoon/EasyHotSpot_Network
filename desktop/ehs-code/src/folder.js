// A project on this computer: an ordinary folder, kept the same as this person's desk in the box (apps/ide/desk.py).
//
//   base    what both sides had the last time, file by file (its hash; texts also as a whole, for merging)
//   round   what changed here goes there, what changed there comes here; both changed: the lines of both; the same lines: both files stay
//   commits made without the box wait in a row, each with the texts it had, and are made in the box in their order
//   rows    every version of every file written here, for the time machine while the box is away
'use strict';
const fs = require('fs');
const fsp = fs.promises;
const path = require('path');
const crypto = require('crypto');
const zlib = require('zlib');
const { merge } = require('./merge');

class Offline extends Error {}
const SKIP = new Set(['.git', 'node_modules', '.venv', 'venv', '__pycache__', '.next', '.nuxt', '.gradle', '.dart_tool', '.home', '.cache']), MARK = '.ehs-code', MOST = 5e6, TEXT = 1.5e6, MANY = 25;
const sha = (b) => crypto.createHash('sha1').update(b).digest('hex'), low = (s) => s.normalize('NFC').toLowerCase(), isText = (b) => { if (b.length > TEXT || b.subarray(0, 8000).includes(0)) return false; try { new TextDecoder('utf-8', { fatal: true }).decode(b); return true; } catch { return false; } };
const BADWIN = /[<>:"|?*\x00-\x1f\\]|[. ]$|^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i;
/** May a file have this name here? → why not, or '' */
const wrong = (p, win = process.platform === 'win32') => (!p || p.split('/').some((x) => !x || x === '.' || x === '..') || p.startsWith('.git/') || p === '.git' ? 'That is not a file name.' : win && p.split('/').some((x) => BADWIN.test(x)) ? 'Windows does not allow this name.' : win && p.length > 200 ? 'The name is too long for Windows.' : '');
const dirOf = (p) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '');
const mark = (p, word) => { const n = p.slice(p.lastIndexOf('/') + 1), i = n.lastIndexOf('.'), d = dirOf(p); return `${d ? d + '/' : ''}${i > 0 ? n.slice(0, i) : n} (${word})${i > 0 ? n.slice(i) : ''}`; };

class Folder {
  /** remote: {have, bring(paths), put(files, gone), commit(message, paths), ui(d)}. trash(file). ask(where, n) → true, false (keep), null (later). on(what, data) */
  constructor({ name, root, state, remote, pc = 'computer', trash, ask, on = () => {} }) {
    Object.assign(this, { name, root, dir: state, remote, pc, trash, ask, on }); this.problems = {}; this.at = 0; this.todo = 0;
    this.s = { files: {}, git: null, texts: {}, log: [], commits: [], notes: [], ui: null, rows: [], n: 0 }; try { Object.assign(this.s, JSON.parse(fs.readFileSync(path.join(state, 'state.json'), 'utf8'))); } catch { /* the first time */ }
    this.seen = this.s.seen || {}; this.lock = Promise.resolve();
  }
  save() { this.s.seen = this.seen; fs.mkdirSync(this.dir, { recursive: true }); const f = path.join(this.dir, 'state.json'); fs.writeFileSync(f + '.tmp', JSON.stringify(this.s), { mode: 0o600 }); fs.renameSync(f + '.tmp', f); }
  /** One after the other: a round, and what an editor writes. */
  alone(f) { const p = this.lock.then(f, f); this.lock = p.catch(() => {}); return p; }

  abs(p) { const w = wrong(p); if (w) throw new Error(w); return path.join(this.root, ...p.split('/')); }
  /** Never through a link out of the folder. */
  async within(p) { const f = this.abs(p), top = await fsp.realpath(this.root); let d = path.dirname(f); for (;;) { try { const r = await fsp.realpath(d); if (r !== top && !r.startsWith(top + path.sep)) throw new Error('That is not in the project.'); break; } catch (e) { if (e.code !== 'ENOENT' && e.code !== 'ENOTDIR') throw e; d = path.dirname(d); } } return f; }

  // ------------------------------------------------------------------ texts, by their hash
  blob(h) { return path.join(this.dir, 'texts', h.slice(0, 2), h); }
  keep(b, h = sha(b)) { if (b.length <= MOST && !fs.existsSync(this.blob(h))) { fs.mkdirSync(path.dirname(this.blob(h)), { recursive: true }); fs.writeFileSync(this.blob(h) + '.tmp', zlib.deflateSync(b, { level: 4 })); fs.renameSync(this.blob(h) + '.tmp', this.blob(h)); } return h; }
  kept(h) { try { return zlib.inflateSync(fs.readFileSync(this.blob(h))); } catch { return null; } }
  row(p, h, by) { const last = this.s.rows.findLast((r) => r.path === p); if (last && last.sha === h) return; this.s.rows.push({ id: ++this.s.n, path: p, sha: h, by, at: new Date().toISOString(), size: h ? (this.kept(h) || '').length : 0 }); if (this.s.rows.length > 2500) this.s.rows.splice(0, 500); }
  /** Texts nobody points to any more go. */
  sweep() {
    const use = new Set([...Object.values(this.s.files).map((f) => f.sha), ...this.s.rows.map((r) => r.sha), ...this.s.commits.flatMap((c) => [...Object.values(c.files), ...Object.values(c.prev)]), ...Object.values(this.s.texts)]), top = path.join(this.dir, 'texts');
    try { for (const d of fs.readdirSync(top)) for (const f of fs.readdirSync(path.join(top, d))) if (!use.has(f)) fs.rmSync(path.join(top, d, f), { force: true }); } catch { /* nothing kept yet */ }
  }

  // ------------------------------------------------------------------ what is here
  /** {files: Map(path → {size, mtime}), dirs} */
  async scan() {
    const files = new Map(), dirs = []; this.big = 0;
    const walk = async (d, base) => { for (const e of await fsp.readdir(d, { withFileTypes: true })) { const n = e.name.normalize('NFC'), p = base + n; if (e.isSymbolicLink() || n.startsWith(MARK) || /^\..*\.ehs-new$/.test(n)) continue; if (e.isDirectory()) { if (!SKIP.has(n)) { dirs.push(p); await walk(path.join(d, e.name), p + '/'); } } else if (e.isFile()) { let s; try { s = await fsp.lstat(path.join(d, e.name)); } catch { continue; } if (files.size < 20000) files.set(p, { size: s.size, mtime: s.mtimeMs }); else this.big = files.size; } } };
    await walk(this.root, ''); return { files, dirs: dirs.sort() };
  }
  async hash(p, f) { const o = this.seen[p]; if (o && o.size === f.size && o.mtime === f.mtime) return o.sha; const h = sha(await fsp.readFile(await this.within(p))); if (Date.now() - f.mtime > 1500) this.seen[p] = { ...f, sha: h }; else delete this.seen[p]; return h; }
  async read(p) { return fsp.readFile(await this.within(p)); }

  /** Writes a file whole or not at all, and only over what it was (was: its hash; '' for none; undefined: whatever is there). */
  async place(p, data, was) {
    const f = await this.within(p), dir = path.dirname(f); await fsp.mkdir(dir, { recursive: true }); const t = path.join(dir, `.${path.basename(f).slice(0, 80)}.ehs-new`); let mode; try { mode = (await fsp.stat(f)).mode; } catch { /* new */ }
    await fsp.writeFile(t, data, mode ? { mode } : {});
    try { if (was !== undefined) { let now = ''; try { now = sha(await fsp.readFile(f)); } catch (e) { if (e.code !== 'ENOENT') throw e; } if (now !== was) throw Object.assign(new Error('It changed meanwhile.'), { moved: true }); } await fsp.rename(t, f); } catch (e) { await fsp.rm(t, { force: true }); throw e; }
    delete this.seen[p];
  }
  async prune(p) { for (let d = dirOf(p); d; d = dirOf(d)) try { await fsp.rmdir(this.abs(d)); } catch { return; } }

  // ------------------------------------------------------------------ the round
  run() { return (this.running = this.running || this.alone(() => this.round()).finally(() => { this.running = null; })); }
  async round() {
    this.problems = {}; const s = this.s;
    if (!fs.existsSync(path.join(this.root, MARK))) { if (Object.keys(s.files).length) throw new Error(`The folder ${this.root} is not there. Nothing is changed in the box.`); await fsp.mkdir(this.root, { recursive: true }); await fsp.writeFile(path.join(this.root, MARK), `EasyCode keeps this folder the same as the project ${this.name} in your box. Leave this file here.\n`); }
    let R = await this.remote.have(); if (R.full) throw new Error('This project has too many files to keep on a computer.');
    if (s.commits.length) R = await this.replay(R);
    if (s.ui) { await this.remote.ui(s.ui).catch((e) => { if (e instanceof Offline) throw e; }); s.ui = null; }
    const L = await this.scan(); if (this.big) throw new Error('This project has too many files to keep on a computer.');
    const large = new Set(R.large || []), all = new Set([...L.files.keys(), ...Object.keys(R.files), ...Object.keys(s.files)]), pull = [], push = [], goneHere = [], goneThere = [], both = []; const names = new Map();
    for (const p of Object.keys(R.files)) { const k = low(p); if (names.has(k)) this.problems[p] = `The same name as ${names.get(k)}, with other capitals.`; else names.set(k, p); }
    for (const p of all) {
      if (large.has(p)) { if (L.files.has(p) && !s.files[p]) this.problems[p] = 'Larger than 5 MB: it stays as it is on both sides.'; delete s.files[p]; continue; }
      const f = L.files.get(p), r = R.files[p] ? R.files[p][0] : '', b = s.files[p] ? s.files[p].sha : ''; if (this.problems[p] && !f) continue;
      const w = wrong(p); if (w) { if (r || f) this.problems[p] = w; continue; }
      if (f && f.size > MOST) { this.problems[p] = 'Larger than 5 MB: it stays on this computer.'; continue; }
      let l = ''; if (f) try { l = await this.hash(p, f); } catch (e) { this.problems[p] = e.code === 'EBUSY' || e.code === 'EPERM' || e.code === 'EACCES' ? 'Another program holds it.' : e.message; continue; }
      if (l === r) { if (l) s.files[p] = { sha: l }; else delete s.files[p]; continue; }
      if (r === b) l ? push.push([p, l, r]) : goneHere.push([p, r]); else if (l === b) r ? pull.push([p, r, l]) : goneThere.push([p, l]);
      else if (!l) pull.push([p, r, '']); else if (!r) push.push([p, l, '']); else both.push([p, l, r, b]);           // a change is worth more than a deletion
    }
    for (const [list, where, back] of [[goneHere, 'box', (x) => pull.push([x[0], x[1], ''])], [goneThere, 'here', (x) => push.push([x[0], x[1], ''])]]) {
      const n = Object.keys(s.files).length; if (list.length > MANY && list.length > n / 3) { const y = await this.ask(where, list.length, this.name); if (y === null) { list.length = 0; this.problems[''] = 'Many files were deleted. Nothing is deleted on the other side until you say so.'; } else if (y === false) list.splice(0).forEach(back); }
    }
    this.todo = pull.length + push.length + both.length + goneHere.length + goneThere.length; const step = (n = 1) => { this.todo = Math.max(0, this.todo - n); this.on('step', { todo: this.todo }); }; if (this.todo) step(0);

    // both changed: their text is fetched, and both changes go in
    for (let i = 0; i < both.length; i += 100) {
      const part = both.slice(i, i + 100), got = await this.bring(part.map((x) => [x[0], x[2]]));
      for (const [p, l, r, b] of part) {
        const theirs = got[p]; step(); if (!theirs) { this.again = true; continue; }
        const mine = await this.read(p); if (sha(mine) !== l) { this.again = true; continue; } const old = b && this.kept(b); let m = null;
        if (isText(mine) && isText(theirs) && (old ? isText(old) : true)) m = merge(old ? old.toString() : '', mine.toString(), theirs.toString());
        try {
          this.keep(mine, l); this.keep(theirs, r); this.row(p, l, 'you');
          if (m !== null) { const d = Buffer.from(m); await this.place(p, d, l); this.keep(d); this.row(p, sha(d), 'both'); s.files[p] = { sha: r }; if (sha(d) !== r) push.push([p, sha(d), r]); this.on('merged', { path: p }); } else {
            let c = mark(p, `${this.pc} ${new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}`), k = c; for (let n = 2; L.files.has(k) || R.files[k] || fs.existsSync(this.abs(k)); n++) k = c.replace(/\)(?=(\.[^.]*)?$)/, ` ${n})`);
            await this.place(k, mine, ''); await this.place(p, theirs, l); s.files[p] = { sha: r }; push.push([k, l, '']); L.files.set(k, 1); this.row(p, r, 'box'); this.on('two', { path: p, copy: k });
          }
        } catch (e) { this.trouble(p, e); }
      }
      this.save();
    }
    // from the box
    for (let i = 0; i < pull.length;) {
      const part = pull.slice(i, i + 300), got = await this.bring(part.map((x) => [x[0], x[1]])); i += part.length;
      for (const [p, r, l] of part) {
        const d = got[p]; step(); if (!d) { this.again = true; continue; }
        try { const f = this.abs(p); if (l) { const o = await this.read(p); if (sha(o) !== l) { this.again = true; continue; } if (isText(o)) { this.keep(o, l); this.row(p, l, 'before'); } } else if (fs.existsSync(f)) { this.problems[p] = 'Something else has this name here.'; continue; } await this.place(p, d, l); if (isText(d)) this.keep(d, r); s.files[p] = { sha: r }; this.row(p, isText(d) ? r : '', 'box'); this.on('down', { path: p }); } catch (e) { this.trouble(p, e); }
      }
      this.save();
    }
    for (const [p, l] of goneThere) { step(); try { const o = await this.read(p); if (sha(o) !== l) { this.again = true; continue; } if (isText(o)) { this.keep(o, l); this.row(p, l, 'before'); this.row(p, '', 'box'); } await this.trash(this.abs(p)); delete s.files[p]; delete this.seen[p]; await this.prune(p); this.on('down', { path: p }); } catch (e) { this.trouble(p, e); } }
    // to the box
    const send = async (files, gone) => {
      if (!files.length && !gone.length) return; const a = await this.remote.put(files.map((x) => ({ path: x.p, data: x.d.toString('base64'), base: x.base })), gone.map(([p, base]) => ({ path: p, base })));
      for (const x of files) { step(); if (a.done[x.p]) { s.files[x.p] = { sha: a.done[x.p] }; if (isText(x.d)) this.keep(x.d); this.on('up', { path: x.p }); } else if (x.p in a.other) this.again = true; else this.problems[x.p] = a.bad[x.p] || 'The box did not take it.'; }
      for (const [p] of gone) { step(); if (p in a.done) { delete s.files[p]; this.on('up', { path: p }); } else if (p in a.other) this.again = true; else this.problems[p] = a.bad[p] || 'The box did not delete it.'; } this.save();
    };
    let q = [], n = 0; for (let i = 0; i < goneHere.length; i += 300) await send([], goneHere.slice(i, i + 300));
    for (const [p, l, base] of push) { let d; try { d = await this.read(p); } catch (e) { if (e.code === 'ENOENT') this.again = true; else this.trouble(p, e); continue; } if (sha(d) !== l) { this.again = true; continue; } if (q.length && (n + d.length > 3e6 || q.length >= 200)) { await send(q, []); q = []; n = 0; } q.push({ p, d, base }); n += d.length; }
    await send(q, []);
    this.git(goneHere.length || push.length || both.length ? await this.remote.have() : R); for (const p of Object.keys(this.seen)) if (!L.files.has(p)) delete this.seen[p];
    this.todo = 0; this.at = Date.now(); this.sweep(); this.save(); const more = this.again; this.again = false; if (more) this.on('again'); return !more;
  }
  trouble(p, e) { if (e instanceof Offline) throw e; if (e.code === 'ENOSPC') throw new Error('This computer has no room left.'); if (e.moved) this.again = true; else this.problems[p] = ['EBUSY', 'EPERM', 'EACCES'].includes(e.code) ? 'Another program holds it.' : e.message; }
  /** Only what is really the announced text counts. */
  async bring(rows) { const want = new Map(rows), out = {}; let left = rows.map((x) => x[0]); while (left.length) { const a = await this.remote.bring(left); for (const [p, d] of Object.entries(a.files)) if (d !== null) { const b = Buffer.from(d, 'base64'); if (sha(b) === want.get(p)) out[p] = b; } if (!a.left || a.left.length >= left.length) break; left = a.left; } return out; }
  git(R) { const s = this.s; s.git = R.git ? { ...R.git, main: R.main } : null; s.why = R.why || ''; s.log = R.log || []; s.light = R.light; s.texts = {}; for (const [p, t] of Object.entries(R.texts || {})) s.texts[p] = this.keep(Buffer.from(t)); }

  // ------------------------------------------------------------------ Git without the box
  /** What a file was at the last commit: its hash, '' (was not there), or null (nobody knows here). */
  head(p) {
    const c = this.s.commits.findLast((x) => p in x.files); if (c) return c.files[p]; const g = this.s.git, f = g && g.files.find((x) => x.path === p || x.from === p);
    if (f) return f.from === p ? null : f.s === '?' || f.s === 'A' || f.s === 'R' ? '' : this.s.texts[p] ?? null; return this.s.files[p] ? this.s.files[p].sha : '';
  }
  async status() {
    const { files } = await this.scan(), out = [], g = this.s.git;
    for (const p of [...new Set([...files.keys(), ...Object.keys(this.s.files), ...(g ? g.files.map((x) => x.path) : []), ...this.s.commits.flatMap((c) => Object.keys(c.files))])].sort()) {
      const f = files.get(p), h = this.head(p); let l = ''; if (f) try { l = await this.hash(p, f); } catch { continue; } if (l === h) continue; if (!l && !h) continue; out.push({ path: p, s: !h && h !== null ? '?' : l ? 'M' : 'D', from: '' });
    }
    return { branch: g ? g.branch : '', ahead: this.s.commits.length, behind: 0, files: out.slice(0, 2000), clash: false, protected: !!(g && g.protected), light: true };
  }
  async commit(message, paths) {
    message = String(message || '').trim().slice(0, 4000); if (!message) throw new Error('Say in a few words what you changed.'); if (!paths.length) throw new Error('Choose the files that belong to it.'); const g = this.s.git;
    if (!g) throw new Error('Git needs the box here.'); if (g.protected) throw new Error(`“${g.branch}” is protected: with the box, make a new branch first.`); if (g.clash) throw new Error('A merge is not finished. That needs the box.');
    const files = {}, prev = {}; for (const p of paths.slice(0, 2000)) { let d = null; try { d = await this.read(p); } catch (e) { if (e.code !== 'ENOENT') throw e; } if (d && d.length > MOST) throw new Error(`${p} is larger than 5 MB.`); const c = this.s.commits.findLast((x) => p in x.files); prev[p] = c ? c.files[p] : this.s.files[p] ? this.s.files[p].sha : ''; files[p] = d ? this.keep(d) : ''; }
    const id = `here-${++this.s.n}`; this.s.commits.push({ id, message, files, prev, at: new Date().toISOString() }); this.save(); return id;
  }
  /** The box is back: the commits, one after the other. What cannot be committed as it was stays as a change, and is told. */
  async replay(R) {
    const s = this.s;
    while (s.commits.length) {
      const c = s.commits[0], ps = Object.keys(c.files), now = (p) => (R.files[p] ? R.files[p][0] : ''); let why = '';
      if (R.git && s.git && R.git.branch !== s.git.branch) why = `the desk in the box is on the branch ${R.git.branch} now`; else if (ps.some((p) => now(p) !== c.prev[p] && now(p) !== c.files[p])) why = 'somebody changed the same files meanwhile';
      if (!why) try {
        const up = ps.filter((p) => c.files[p] && now(p) !== c.files[p]), gone = ps.filter((p) => !c.files[p] && now(p)), a = await this.remote.put(up.map((p) => ({ path: p, data: this.kept(c.files[p]).toString('base64'), base: now(p) })), gone.map((p) => ({ path: p, base: now(p) })));
        if (Object.keys(a.other).length || Object.keys(a.bad).length) why = Object.values(a.bad)[0] || 'somebody changed the same files meanwhile';
        for (const p of ps) if (p in a.done || !(p in a.other || p in a.bad)) { if (c.files[p]) s.files[p] = { sha: c.files[p] }; else delete s.files[p]; } this.save();
        if (!why) { R = await this.remote.have(); const left = R.git ? R.git.files.map((f) => f.path) : ps, mine = ps.filter((p) => left.includes(p)); if (mine.length) await this.remote.commit(c.message, mine); }
      } catch (e) { if (e instanceof Offline) throw e; why = e.message; }
      if (why) { const n = s.commits.splice(0); s.notes.push({ at: new Date().toISOString(), text: `${n.map((x) => `“${x.message.split('\n')[0]}”`).join(', ')} ${n.length > 1 ? 'are' : 'is'} not committed: ${why}. The changes are all there, as changes.` }); this.on('note', s.notes.at(-1)); } else { s.commits.shift(); this.on('commit', { message: c.message }); }
      R = await this.remote.have(); this.save();
    }
    return R;
  }

  // ------------------------------------------------------------------ what an editor does, without the box
  write(p, data, base) { return this.alone(async () => { let was = null; try { was = await this.read(p); } catch (e) { if (e.code !== 'ENOENT') throw e; } const now = was ? sha(was) : '', h = sha(data); if (base !== undefined && base !== null && now !== base && now !== h) throw Object.assign(new Error('This file changed meanwhile.'), { changed: true, text: was ? was.toString() : null, sha: now }); if (now === h) return h; if (was && isText(was)) { this.keep(was, now); this.row(p, now, 'before'); } await this.place(p, data, now); if (isText(data)) { this.keep(data, h); this.row(p, h, 'you'); } this.save(); return h; }); }
  remove(p) { return this.alone(async () => { const f = await this.within(p), st = await fsp.lstat(f).catch(() => null); if (!st) throw new Error(`${p} is not there.`); const { files } = st.isDirectory() ? await this.scan() : { files: new Map([[p, 1]]) }; for (const x of files.keys()) if (x === p || x.startsWith(p + '/')) { const d = await this.read(x).catch(() => null); if (d && isText(d)) { this.keep(d); this.row(x, sha(d), 'before'); this.row(x, '', 'you'); } } await this.trash(f); this.save(); }); }
  move(a, b) { return this.alone(async () => { if (a === b || b.startsWith(a + '/')) throw new Error('A folder cannot go into itself.'); const x = await this.within(a), y = await this.within(b); if (!fs.existsSync(x)) throw new Error(`${a} is not there.`); if (fs.existsSync(y) && low(a) !== low(b)) throw new Error(`${b} exists already.`); await fsp.mkdir(path.dirname(y), { recursive: true }); await fsp.rename(x, y); }); }
  async mkdir(p) { await fsp.mkdir(await this.within(p), { recursive: true }); }
  /** How many changes wait for the box. */
  async waits() { if (!fs.existsSync(path.join(this.root, MARK))) return 0; const { files } = await this.scan(); let n = this.s.commits.length; for (const [p, f] of files) if (!this.problems[p] && f.size <= MOST) try { if ((this.s.files[p] || {}).sha !== await this.hash(p, f)) n++; } catch { /* held */ } for (const p of Object.keys(this.s.files)) if (!files.has(p)) n++; return n; }
}

module.exports = { Folder, Offline, sha, isText, wrong, SKIP, MARK };
