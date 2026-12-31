// The files on this computer and the files in the box, kept the same. Both sides may change while they do not see each other.
//
// What was the same the last time is written down (the base). Each side is compared with it, so it is known WHO changed something:
//   only the box      → it comes here          only here       → it goes to the box
//   both, the same    → fine                   both, different → both stay: the version from here becomes a file of its own beside it
// Nothing is ever simply gone: what is deleted here goes to the box's bin, what is deleted there goes to this computer's recycle bin, and
// a change always wins over a deletion. Many deletions at once are asked about first. A file is compared by its content (sha256), not by
// its date or version number.
'use strict';
const fs = require('fs');
const fsp = fs.promises;
const path = require('path');
const crypto = require('crypto');

const MARK = '.ehs-business';                                    // stands in the folder: without it nothing is ever deleted
const JUNK = /^(~\$.*|\.~lock.*|~.*\.tmp|.*\.tmp|.*\.part|.*\.crdownload|thumbs\.db|desktop\.ini|\.ds_store|\.ehs-.*)$/i;
const OFFICE = /\.(ehdoc|ehsheet|ehslides|ehdesign)$/i;
const RESERVED = /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i;
const WORD = { 'EBUSY': 'It is open in another program.', 'EPERM': 'It is open in another program.', 'EACCES': 'This computer does not allow it.', 'ENOSPC': 'This computer has no room left.', 'ENAMETOOLONG': 'Its name is too long for this computer.' };

const sha = (buf) => crypto.createHash('sha256').update(buf).digest('hex');
const shaFile = (p) => new Promise((ok, no) => { const h = crypto.createHash('sha256'); fs.createReadStream(p).on('data', (d) => h.update(d)).on('end', () => ok(h.digest('hex'))).on('error', no); });
const low = (s) => s.normalize('NFC').toLowerCase();
const join = (a, b) => (a ? `${a}/${b}` : b);
const dirOf = (rel) => (rel.includes('/') ? rel.slice(0, rel.lastIndexOf('/')) : '');
const leaf = (rel) => rel.slice(rel.lastIndexOf('/') + 1);
const inside = (rel, dir) => rel === dir || rel.startsWith(dir + '/');

/** A name every computer accepts. */
function safe(name) {
  let n = String(name).normalize('NFC').replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').replace(/[. ]+$/, '').trim() || '_';
  if (RESERVED.test(n) || JUNK.test(n) || n === MARK) n = '_' + n;
  return n;
}
/** "Report.pdf" → "Report (2).pdf", the first that is free. */
function free(name, taken) {
  if (!taken.has(low(name))) return name;
  const dot = name.lastIndexOf('.'), stem = dot > 0 ? name.slice(0, dot) : name, ext = dot > 0 ? name.slice(dot) : '';
  for (let i = 2; ; i++) { const n = `${stem} (${i})${ext}`; if (!taken.has(low(n))) return n; }
}

/** Is this the name here for that name in the box: the same, or with a number because the first was taken? */
const fits = (here, there) => low(here) === low(there) || low(here.replace(/ \(\d+\)(?=(\.[^.]*)?$)/, '')) === low(there);

class Offline extends Error {}                                   // the box went away in the middle: stop, go on later
class Conflict extends Error {}                                  // the box has another content than we thought

class Sync {
  /** remote: see remote.js. trash(path): this computer's recycle bin. ask(kind, count) → true | false | null (not now). */
  constructor({ root, state, remote, trash, ask, on = () => {}, pc = 'this computer', settle = 2000, reserve = 2 * 1024 ** 3 }) {
    Object.assign(this, { root, file: state, remote, trash, ask, on, pc, settle, reserve });
    this.base = { spaces: {}, dirs: {}, files: {}, local: {}, alias: {}, off: [], max: 1024 ** 3 };
    try { Object.assign(this.base, JSON.parse(fs.readFileSync(state, 'utf8'))); } catch { /* the first time */ }
    this.problems = {}; this.running = null; this.again = false; this.at = 0; this.saved = 0; this.writes = new Map();
  }

  abs(rel) { return path.join(this.root, ...rel.split('/')); }
  save(now = true) {
    if (!now && Date.now() - this.saved < 1000) return;
    this.saved = Date.now();
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    fs.writeFileSync(this.file + '.tmp', JSON.stringify(this.base), { mode: 0o600 });
    fs.renameSync(this.file + '.tmp', this.file);
  }

  // ---------------------------------------------------------------- what is here
  async scan() {
    const dirs = new Set(), files = new Map(), junk = new Set();
    const walk = async (rel) => {
      let rows;
      try { rows = await fsp.readdir(this.abs(rel), { withFileTypes: true }); } catch (e) { if (e.code === 'ENOENT') return; throw e; }
      for (const r of rows) {
        const p = join(rel, r.name.normalize('NFC'));
        if (JUNK.test(r.name) || r.name === MARK) { if (rel) junk.add(rel); continue; }
        if (r.isDirectory()) { dirs.add(p); await walk(p); } else if (r.isFile()) {
          try { const s = await fsp.stat(this.abs(p)); files.set(p, { size: s.size, mtime: s.mtimeMs }); } catch (e) { if (e.code !== 'ENOENT') throw e; }
        }
      }
    };
    await walk('');
    return { dirs, files, junk };
  }

  /** The content of a file here. Only read when its size or date is not what we remember. */
  async hash(rel, l, b) {
    if (l.sha) return l.sha;
    if (b && b.rel === rel && b.size === l.size && b.mtime === l.mtime) return (l.sha = b.sha);
    return (l.sha = await shaFile(this.abs(rel)));
  }

  // ---------------------------------------------------------------- what the box has, and where it goes here
  plan(tree) {
    const dirs = new Map(), files = new Map(), taken = new Map(), kids = new Map();
    const want = tree.spaces.filter((s) => !this.base.off.includes(s.id));
    const name = (dir, id, n, old) => { const t = taken.get(dir) || taken.set(dir, new Set()).get(dir); const plain = safe(n), keep = !t.has(low(plain)) ? plain : old && dirOf(old.rel) === dir && fits(leaf(old.rel), plain) && !t.has(low(leaf(old.rel))) ? leaf(old.rel) : free(plain, t); t.add(low(keep)); return join(dir, keep); };
    const first = (old, n) => (old ? (leaf(old.rel) === safe(n) ? 0 : 1) : 2);
    for (const f of tree.folders) (kids.get(f[1]) || kids.set(f[1], []).get(f[1])).push(f);
    const place = (id, parent, n, dir, edit) => {
      const rel = name(dir, id, n, this.base.dirs[id]); dirs.set(id, { parent, name: n, rel, edit });
      // those we know keep their place, so a new one never pushes an old one aside
      for (const k of (kids.get(id) || []).sort((a, b) => first(this.base.dirs[a[0]], a[2]) - first(this.base.dirs[b[0]], b[2]) || (a[0] < b[0] ? -1 : 1))) place(k[0], id, k[2], rel, edit);
    };
    for (const s of want) place(s.id, '', s.name, '', s.edit);
    for (const f of [...tree.files].sort((a, b) => first(this.base.files[a[0]], a[2]) - first(this.base.files[b[0]], b[2]) || (a[0] < b[0] ? -1 : 1))) {
      const d = dirs.get(f[1]); if (!d) continue;
      files.set(f[0], { dir: f[1], name: f[2], ver: f[3], size: f[4], sha: f[5], at: f[6], rel: name(d.rel, f[0], f[2], this.base.files[f[0]]), edit: d.edit });
    }
    return { dirs, files };
  }

  // ---------------------------------------------------------------- one round
  run(quick = false) {
    this.quick = quick && !this.running;
    if (this.running) { this.again = true; return this.running; }
    this.running = (async () => {
      let r; do { this.again = false; r = await this.round(); } while (this.again && !this.stopped);
      return r;
    })().finally(() => { this.running = null; });
    return this.running;
  }

  async round() {
    this.problems = {}; let n = 0;
    const known = Object.keys(this.base.files).length;
    if (known && !fs.existsSync(path.join(this.root, MARK))) { this.problems[''] = 'The folder on this computer is not there any more. Choose it again in the settings.'; this.on('state'); return { gone: true }; }
    fs.mkdirSync(this.root, { recursive: true });
    if (!known) fs.writeFileSync(path.join(this.root, MARK), 'EHS Business Apps keeps this folder the same as your files in the box.\n');
    const tree = await this.remote.tree(), R = this.plan(tree), L = await this.scan(), B = this.base;
    if (B.user && tree.user && tree.user !== B.user) throw new Error(`This folder belongs to ${B.user}.`);          // never mix two people
    if (tree.user) B.user = tree.user;
    B.ro = Object.fromEntries(tree.spaces.filter((s) => !s.edit).map((s) => [s.id, 1])); B.spaces = Object.fromEntries(tree.spaces.map((s) => [s.id, { name: s.name, team: s.team, edit: s.edit }]));
    const step = (what, rel) => { n++; this.on('step', { what, rel }); this.save(false); };
    const tried = async (rel, f) => { try { return await f(); } catch (e) { if (e instanceof Offline || e instanceof Conflict) throw e; this.problems[rel] = WORD[e.code] || e.message; return undefined; } };
    const byRel = new Map(Object.entries(B.files).map(([id, b]) => [low(b.rel), id])), fresh = new Set(), now = Date.now();
    // a space that is not kept here any more: its files stay where they are, and are no longer ours
    for (const [id, b] of Object.entries(B.files)) if (B.off.some((s) => this.within(b.dir, s))) delete B.files[id];
    for (const [id] of Object.entries(B.dirs)) if (B.off.some((s) => this.within(id, s))) delete B.dirs[id];
    const tops = [...R.dirs.values()].filter((d) => !d.parent).map((d) => d.rel), lost = tops.filter((t) => !L.dirs.has(t));
    this.wasDir = new Set(Object.values(B.dirs).map((d) => d.rel));
    for (const [rel, l] of L.files) if (!byRel.has(low(rel)) && tops.some((t) => inside(rel, t))) { if (now - l.mtime < this.settle && now >= l.mtime) this.later(); else fresh.add(rel); }

    // renamed or moved here: a file we miss, and a new one with the same content
    const moves = new Map(), names = B.names || {};
    for (const [id, to] of Object.entries(names)) { if (B.files[id] && L.files.has(to)) { moves.set(id, to); fresh.delete(to); } delete names[id]; }
    const missing = Object.entries(B.files).filter(([id, b]) => !L.files.has(b.rel) && !moves.has(id));
    if (missing.length && fresh.size) {
      const bySha = new Map();
      for (const rel of fresh) { const l = L.files.get(rel); if (missing.some(([, b]) => b.size === l.size)) await tried(rel, async () => { const h = await this.hash(rel, l); (bySha.get(h) || bySha.set(h, []).get(h)).push(rel); }); }
      for (const [id, b] of missing) { const c = bySha.get(b.sha); if (c && c.length) { c.sort((x, y) => (leaf(y) === leaf(b.rel)) - (leaf(x) === leaf(b.rel)) || (dirOf(y) === dirOf(b.rel)) - (dirOf(x) === dirOf(b.rel))); const to = c.shift(); moves.set(id, to); fresh.delete(to); } }
    }

    await this.dirMoves(R, L, moves, fresh, step, tried);

    // ---- folders of the box
    for (const [id, d] of [...R.dirs].sort((a, b) => a[1].rel.length - b[1].rel.length)) {
      const old = B.dirs[id];
      if (!L.dirs.has(d.rel) && (!old || old.rel !== d.rel || !d.parent)) { await fsp.mkdir(this.abs(d.rel), { recursive: true }); L.dirs.add(d.rel); }
      if (!old || old.rel !== d.rel || old.name !== d.name || old.parent !== d.parent) B.dirs[id] = { parent: d.parent, name: d.name, rel: d.rel };
    }

    // ---- files both know, or one of them
    const pull = [], push = [], drop = [], bin = [], there2 = [];
    for (const [id, b] of Object.entries(B.files)) {
      const r = R.files.get(id), rel = moves.get(id) || b.rel, l = L.files.get(rel);
      if (l) {
        const h = await tried(rel, () => this.hash(rel, l, b)); if (h === undefined) continue;
        const here = h !== b.sha;
        if (!r) { if (here) { delete B.files[id]; fresh.add(rel); } else bin.push([id, rel]); continue; }          // deleted in the box
        const own = here && b.from && b.from === r.sha, there = r.sha !== b.sha && !own;                             // own: written on top of just that version, which did not come here in time
        if (own) r.was = r.sha;
        if (here && there) { if (h === r.sha) this.set(id, r, rel, l); else { const c = await tried(rel, () => this.aside(rel, L)); if (c) { fresh.add(c); this.on('conflict', { id, rel, copy: c }); pull.push([id, r, rel]); } } } else if (there) pull.push([id, r, rel]); else if (here) push.push([id, r, rel, l]);
        const both = r.name !== b.name || r.dir !== b.dir;                                                          // renamed there too: the box's name wins
        if (moves.has(id) && !both) await tried(rel, () => this.movedHere(id, r, rel, R, step));
        else if (r.rel !== rel && !(here && there)) there2.push([id, r, rel]);
      } else if (!r) delete B.files[id]; else if (r.sha !== b.sha || !r.edit || lost.some((t) => inside(b.rel, t))) pull.push([id, r, r.rel]);     // a whole main folder that is gone was not meant like that
      else drop.push([id, b.rel, r]);
    }
    await this.movedThere(there2, L, step, tried); for (const x of [...pull, ...push]) if (x[1].now) x[2] = x[1].now;
    // ---- files only the box knows
    for (const [id, r] of R.files) if (!B.files[id]) {
      if (r.size > B.max || Object.entries(this.half()).some(([x, y]) => y === id && L.files.has(x))) continue;
      const l = L.files.get(r.rel);
      if (!l) { pull.push([id, r, r.rel]); continue; }
      const h = await tried(r.rel, () => this.hash(r.rel, l)); if (h === undefined) continue;
      if (h === r.sha) { this.set(id, r, r.rel, l); fresh.delete(r.rel); continue; }
      const c = await tried(r.rel, () => this.aside(r.rel, L)); if (c) { fresh.delete(r.rel); fresh.add(c); pull.push([id, r, r.rel]); }
    }

    // ---- deletions, asked about when there are many
    const many = (k) => k > 25 && k > known / 4;
    for (const [kind, rows] of [['box', drop], ['here', bin]]) if (many(rows.length)) {
      const yes = await this.ask(kind, rows.length);
      if (yes === true) continue;
      if (yes === false) for (const x of rows) { if (kind === 'box') pull.push([x[0], x[2], x[1]]); else { delete B.files[x[0]]; fresh.add(x[1]); } } else this.problems[''] = 'Many files were deleted. I wait for your answer.';
      rows.length = 0;
    }

    // ---- from the box, four at a time
    const pool = async (rows, f, k = 4) => { const q = [...rows]; let bad = null; await Promise.all(Array.from({ length: k }, async () => { while (q.length && !bad) { const x = q.shift(); try { await f(x); } catch (e) { bad = bad || e; } } })); if (bad) throw bad; };
    if (this.quick) for (let i = pull.length - 1; i >= 0; i--) { const [id, r] = pull[i], b = B.files[id]; if (b ? r.size > 8e6 && b.sha !== r.sha : true) pull.splice(i, 1); }      // somebody waits: the rest comes in the next round
    pull.sort((a, b) => (a[1].at < b[1].at ? 1 : -1));                                                              // the newest first
    this.todo = { down: pull.length, up: push.length + fresh.size }; this.on('state');
    await pool(pull, ([id, r, rel]) => tried(rel, async () => { await this.pull(id, r, rel, L); this.todo.down--; step('down', rel); }));

    // ---- to the box: first what an office file may show, then the office files
    const last = (rel) => (OFFICE.test(rel) ? 1 : 0);
    for (const [id, r, rel, l] of push.sort((a, b) => last(a[2]) - last(b[2]))) { await tried(rel, () => this.push(id, r, rel, l, L)); this.todo.up--; step('up', rel); }
    for (const rel of [...fresh].sort((a, b) => last(a) - last(b) || a.length - b.length)) { await tried(rel, () => this.fresh(rel, L, R)); this.todo.up--; step('up', rel); }

    // ---- gone
    for (const [id, rel, r] of drop) await tried(rel, async () => { if (fs.existsSync(this.abs(rel))) return; await this.remote.file(id, { action: 'trash' }); delete B.files[id]; R.files.delete(id); step('gone', rel); return r; });
    for (const [id, rel] of bin) await tried(rel, async () => { const l = L.files.get(rel); if (await this.same(rel, l)) { await this.trash(this.abs(rel)); L.files.delete(rel); delete B.files[id]; step('bin', rel); } else this.later(); });
    await this.folders(R, L, step);
    this.at = Date.now(); this.todo = null; this.save(); this.on('state');
    return { n, problems: Object.keys(this.problems).length };
  }

  within(dir, space) { for (let d = dir, i = 0; d && i < 200; i++) { if (d === space) return true; d = (this.base.dirs[d] || {}).parent; } return false; }
  set(id, r, rel, l) { this.base.files[id] = { dir: r.dir, name: r.name, rel, ver: r.ver, sha: r.sha, size: l.size, mtime: l.mtime }; }
  later() { clearTimeout(this.timer); if (!this.stopped) { this.timer = setTimeout(() => this.on('again'), this.settle + 500); if (this.timer.unref) this.timer.unref(); } }
  async same(rel, l) { try { const s = await fsp.stat(this.abs(rel)); return !!l && s.size === l.size && s.mtimeMs === l.mtime; } catch { return false; } }

  /** Two versions: the one from here gets a name of its own and stays. */
  async aside(rel, L) {
    const d = dirOf(rel), n = leaf(rel), dot = n.lastIndexOf('.'), day = new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
    const taken = new Set([...L.files.keys()].filter((x) => dirOf(x) === d).map((x) => low(leaf(x))));
    const to = join(d, free(safe(`${dot > 0 ? n.slice(0, dot) : n} (${this.pc}, ${day})${dot > 0 ? n.slice(dot) : ''}`), taken)), l = L.files.get(rel);
    await fsp.rename(this.abs(rel), this.abs(to)); L.files.delete(rel); L.files.set(to, { ...l });
    return to;
  }

  async pull(id, r, rel, L) {
    if (!L.files.has(rel)) rel = r.rel;
    const st = await fsp.statfs(this.root).catch(() => null);
    if (st && st.bavail * st.bsize < r.size + this.reserve) throw Object.assign(new Error('This computer has no room left.'), { code: 'ENOSPC' });
    const dir = path.join(this.root, '.ehs-tmp'), tmp = path.join(dir, crypto.randomUUID() + '.part'); const to = this.abs(rel);
    await fsp.mkdir(dir, { recursive: true });
    try {
      const got = await this.remote.download(id, tmp);
      if (r.sha && got !== r.sha) { this.later(); return; }                                                         // it changed while it came: the next round brings the new one
      // it takes the place only of itself, with the content we know. Anything else stands there for a reason
      const l = L.files.get(rel), own = this.base.files[id];
      if (l ? !own || own.rel !== rel || (await this.hash(rel, l, own)) !== own.sha || !(await this.same(rel, l)) : fs.existsSync(to)) { this.later(); this.again = !this.stood; this.stood = !this.stood; return; }
      await fsp.mkdir(path.dirname(to), { recursive: true });
      await fsp.rename(tmp, to);
      const s = await fsp.stat(to); const x = { size: s.size, mtime: s.mtimeMs };
      L.files.set(rel, { ...x, sha: got }); this.set(id, { ...r, sha: got }, rel, x);
    } finally { await fsp.rm(tmp, { force: true }).catch(() => {}); }
  }

  async push(id, r, rel, l, L) {
    if (!r.edit) throw new Error('You may only read this folder. Your change stays on this computer.');
    if (Date.now() - l.mtime < this.settle && !this.writes.has(rel)) { this.later(); return; }
    try {
      if (OFFICE.test(rel)) return await this.office(rel, l, L, (content) => this.remote.saveOffice(id, content, r.was || this.base.files[id].sha), id, r);
      const f = await this.remote.upload({ replace: id, was: r.was || this.base.files[id].sha, name: r.name, path: this.abs(rel), size: l.size, sha: l.sha, mtime: l.mtime });
      if (f) this.set(id, { ...r, ver: f.version, sha: l.sha }, rel, l);
    } catch (e) { if (!(e instanceof Conflict)) throw e; this.again = true; }                                       // the next round sees both sides
    this.save();
    return undefined;
  }

  /** An office file goes through the editor's own door: the box checks it, and what it kept comes back here. */
  async office(rel, l, L, send, id, r) {
    let text = await fsp.readFile(this.abs(rel), 'utf8');
    for (const [a, b] of Object.entries(this.base.alias)) if (text.includes(a)) text = text.split(a).join(b);       // a picture that was only here has its real number now
    let content; try { content = JSON.parse(text || '{}'); } catch { throw new Error('This office file is damaged.'); }
    const f = await send(content), note = (h, now) => { this.base.files[f.id] = { dir: f.dir || r.dir, name: f.name || r.name, rel, ver: f.version, sha: h, size: now.size, mtime: now.mtime }; };
    if (f.sha) { note(f.sha, f.sha === l.sha ? l : { size: -1, mtime: 0 }); this.save(); if (f.sha === l.sha) { L.files.set(rel, { ...l }); this.on('sent', { id: f.id, was: id, rel, rev: f.version }); return f; } }      // the box has it: remembered at once, whatever happens to the line now
    const dir = path.join(this.root, '.ehs-tmp'), tmp = path.join(dir, crypto.randomUUID() + '.part'); await fsp.mkdir(dir, { recursive: true });
    try {
      const got = await this.remote.download(f.id, tmp);
      if (f.sha && got !== f.sha) { this.again = true; return f; }                                                  // not what was sent: nothing here is touched
      let now = l;
      if (await this.same(rel, l)) { await fsp.rename(tmp, this.abs(rel)); const s = await fsp.stat(this.abs(rel)); now = { size: s.size, mtime: s.mtimeMs }; } else now = { size: -1, mtime: 0 };
      note(got, now);
      if (now.size < 0) this.again = true;                                                                          // written again meanwhile: goes out in the next round
      L.files.set(rel, { ...now, sha: got }); this.on('sent', { id: f.id, was: id, rel, rev: f.version }); this.save();
    } finally { await fsp.rm(tmp, { force: true }).catch(() => {}); }
    return f;
  }

  /** The folder in the box for a folder here; made when it is not there yet. */
  async folderFor(rel, R) {
    const hit = [...R.dirs].find(([, d]) => low(d.rel) === low(rel)); if (hit) { if (!hit[1].edit) throw new Error('You may only read this folder. Your file stays on this computer.'); return hit[0]; }
    if (!rel) throw new Error('Put it into one of the folders. Here it stays on this computer only.');
    const up = await this.folderFor(dirOf(rel), R), d = await this.remote.mkdir(up, leaf(rel));
    R.dirs.set(d.id, { parent: up, name: d.name, rel, edit: true }); this.base.dirs[d.id] = { parent: up, name: d.name, rel }; this.save();
    return d.id;
  }

  half() { return (this.base.half = this.base.half || {}); }                            // made in the box, and the line broke before its content was there
  async fresh(rel, L, R) {
    const l = L.files.get(rel); if (!l) return;
    const folder = await this.folderFor(dirOf(rel), R), mine = Object.entries(this.base.local).find(([, x]) => x === rel);
    let f;
    if (OFFICE.test(rel) && l.size) f = await this.office(rel, l, L, async (content) => { const half = this.half()[rel], x = half && R.files.has(half) ? await this.remote.saveOffice(half, content) : await this.remote.newOffice(folder, leaf(rel), content, (id) => { this.half()[rel] = id; this.save(); }); delete this.half()[rel]; return { ...x, dir: folder }; }, mine ? mine[0] : '', { dir: folder, name: leaf(rel) });
    else {
      await this.hash(rel, l);
      f = await this.remote.upload({ folder, name: leaf(rel), path: this.abs(rel), size: l.size, sha: l.sha, mtime: l.mtime });
      if (!f) { this.later(); return; }
      this.base.files[f.id] = { dir: folder, name: f.name, rel, ver: f.version, sha: l.sha, size: l.size, mtime: l.mtime };
    }
    if (mine) { this.base.alias[mine[0]] = f.id; delete this.base.local[mine[0]]; this.on('born', { was: mine[0], id: f.id, rel }); }
    this.save();
  }

  /** A folder renamed or moved here stays the same folder in the box, with the people it is shared with. */
  async dirMoves(R, L, moves, fresh, step, tried) {
    const B = this.base;
    for (const [id, d] of Object.entries(B.dirs).sort((a, b) => a[1].rel.length - b[1].rel.length)) {
      const r = R.dirs.get(id); if (!d.parent || L.dirs.has(d.rel) || !r || !r.edit || r.rel !== d.rel) continue;
      const to = new Set(); let odd = false;
      for (const [fid, rel] of moves) { const b = B.files[fid]; if (!b || !inside(b.rel, d.rel)) continue; const tail = b.rel.slice(d.rel.length); if (rel.endsWith(tail)) to.add(rel.slice(0, -tail.length)); else odd = true; }
      const [now] = to; if (odd || to.size !== 1 || !now || !L.dirs.has(now) || [...R.dirs.values()].some((x) => low(x.rel) === low(now))) continue;
      await tried(now, async () => {
        const up = await this.folderFor(dirOf(now), R);
        if (up !== r.parent) await this.remote.folder(id, { action: 'move', to: up });
        if (leaf(now) !== leaf(d.rel)) await this.remote.folder(id, { action: 'rename', name: leaf(now) });
        const old = d.rel, turn = (x) => { if (inside(x.rel, old)) x.rel = now + x.rel.slice(old.length); };
        Object.values(B.dirs).forEach(turn); Object.values(B.files).forEach(turn); for (const x of R.dirs.values()) turn(x); for (const x of R.files.values()) turn(x);
        Object.assign(d, { parent: up, name: leaf(now) }); Object.assign(r, { parent: up, name: leaf(now) });
        for (const [fid, b] of Object.entries(B.files)) { if (L.files.has(b.rel)) { fresh.delete(b.rel); if (moves.get(fid) === b.rel) moves.delete(fid); } }
        step('moved', now);
      });
    }
  }

  async movedHere(id, r, rel, R, step) {
    const b = this.base.files[id];
    if (!r.edit) throw new Error('You may only read this folder.');
    const to = await this.folderFor(dirOf(rel), R);
    let name = r.name, dir = r.dir;
    if (to !== r.dir) { const f = await this.remote.file(id, { action: 'move', to }); dir = to; name = (f && f.name) || name; }
    if (leaf(rel) !== leaf(b.rel)) { const f = await this.remote.file(id, { action: 'rename', name: leaf(rel) }); name = (f && f.name) || leaf(rel); }
    Object.assign(b, { rel, dir, name }); Object.assign(r, { dir, name, rel }); step('moved', rel);
  }

  /** Renamed or moved in the box. Names may go round in a ring (a becomes b, b becomes a): then one of them steps aside for a moment,
   *  under a name everybody can see. */
  async movedThere(rows, L, step, tried) {
    const go = async (x, to, done) => {
      const [id, r, rel] = x; await fsp.mkdir(path.dirname(this.abs(to)), { recursive: true }); await fsp.rename(this.abs(rel), this.abs(to));
      L.files.set(to, L.files.get(rel)); if (to !== rel) L.files.delete(rel); x[2] = r.now = to; Object.assign(this.base.files[id], done ? { rel: to, dir: r.dir, name: r.name } : { rel: to }); if (done) step('moved', to); else this.save();
    };
    const taken = (to) => [...L.files.keys()].some((k) => low(k) === low(to)) || fs.existsSync(this.abs(to));
    let left = rows.map((x) => x);
    for (let turns = 0; left.length && turns < rows.length * 3 + 5; turns++) {
      const can = left.find(([, r, rel]) => low(r.rel) === low(rel) || !taken(r.rel));
      if (can) { await tried(can[2], () => go(can, can[1].rel, true)); left = left.filter((x) => x !== can); continue; }
      const block = left.find((x) => left.some((y) => y !== x && low(y[1].rel) === low(x[2]))); if (!block) break;    // a new file of this computer stands there: it gets its number first
      const n = leaf(block[2]), dot = n.lastIndexOf('.'), names = new Set([...L.files.keys()].filter((k) => dirOf(k) === dirOf(block[2])).map((k) => low(leaf(k)))); let ok = false;
      await tried(block[2], async () => { await go(block, join(dirOf(block[2]), free(`${dot > 0 ? n.slice(0, dot) : n} (moving)${dot > 0 ? n.slice(dot) : ''}`, names)), false); ok = true; }); if (!ok) left = left.filter((x) => x !== block);
    }
    if (left.length) { this.late = !this.late; if (this.late) this.again = true; }
  }

  /** Empty folders: new ones go to the box, deleted ones go on the other side when nothing is left in them. */
  async folders(R, L, step) {
    const B = this.base, full = (rel) => [...L.files.keys()].some((f) => inside(f, rel));
    for (const [id, b] of Object.entries(B.dirs).sort((a, c) => c[1].rel.length - a[1].rel.length)) {
      const r = R.dirs.get(id), there = fs.existsSync(this.abs(b.rel));
      if (!r) { if (there && !full(b.rel)) await fsp.rmdir(this.abs(b.rel)).catch(() => {}); if (!fs.existsSync(this.abs(b.rel)) || full(b.rel)) delete B.dirs[id]; continue; }
      if (!there && r.parent && r.edit) {                                                                           // deleted here
        const holds = [...R.files.values()].some((f) => f.dir === id) || [...R.dirs.values()].some((d) => d.parent === id);
        if (holds) await fsp.mkdir(this.abs(b.rel), { recursive: true }); else { try { await this.remote.folder(id, { action: 'trash' }); R.dirs.delete(id); delete B.dirs[id]; step('gone', b.rel); } catch (e) { if (e instanceof Offline) throw e; this.problems[b.rel] = e.message; } }
      } else if (!there) await fsp.mkdir(this.abs(b.rel), { recursive: true });
    }
    const rels = new Set(Object.values(B.dirs).map((d) => low(d.rel)));
    for (const rel of [...L.dirs].sort((a, b) => b.length - a.length)) {
      if (rels.has(low(rel)) || !rel.includes('/') || !fs.existsSync(this.abs(rel)) || full(rel)) continue;
      if (L.junk.has(rel)) continue;
      const old = this.wasDir && this.wasDir.has(rel);
      if (old) { await fsp.rmdir(this.abs(rel)).catch(() => {}); continue; }
      try { await this.folderFor(rel, R); rels.add(low(rel)); step('up', rel); } catch (e) { if (e instanceof Offline) throw e; this.problems[rel] = e.message; }
    }
  }

  // ---------------------------------------------------------------- without the box: the app reads and writes here (local.js)
  /** Every file here, with its number in the box, or one of its own that starts with "local-". */
  async list() {
    const L = await this.scan(), ids = new Map([...Object.keys(this.base.files).map((id) => [this.now(id), id]), ...Object.entries(this.base.local).map(([id, rel]) => [rel, id])]), out = []; let made = false;
    for (const [rel, l] of L.files) {
      if (!rel.includes('/')) continue;
      let id = ids.get(rel); if (!id) { id = 'local-' + crypto.randomUUID(); this.base.local[id] = rel; made = true; }
      const b = this.base.files[id]; out.push({ id, rel, name: leaf(rel), dir: dirOf(rel), size: l.size, mtime: l.mtime, ver: b ? b.ver : 1, wait: !b || b.size !== l.size || b.mtime !== l.mtime });
    }
    if (made) this.save();
    return { files: out, dirs: [...L.dirs] };
  }
  now(id) { return (this.base.names || {})[id] || this.base.files[id].rel; }
  relOf(id) { id = this.base.alias[id] || id; const b = this.base.files[id], rel = b ? this.now(id) : this.base.local[id]; return rel && fs.existsSync(this.abs(rel)) ? rel : ''; }
  /** Where the content of this file belongs here, also when it is not here at the moment (its newest version was on its way when the line broke). */
  placeOf(id) { id = this.base.alias[id] || id; return this.relOf(id) || (this.base.files[id] ? this.now(id) : ''); }
  async write(rel, data) { const to = this.abs(rel), tmp = path.join(this.root, '.ehs-tmp', crypto.randomUUID() + '.part'); await fsp.mkdir(path.dirname(tmp), { recursive: true }); await fsp.mkdir(path.dirname(to), { recursive: true }); await fsp.writeFile(tmp, data); await fsp.rename(tmp, to); this.writes.set(rel, Date.now()); }
  async create(dir, name, data) {
    const have = await fsp.readdir(this.abs(dir)).catch(() => []), rel = join(dir, free(safe(name), new Set(have.map(low)))), id = 'local-' + crypto.randomUUID();
    await this.write(rel, data); this.base.local[id] = rel; this.save(); return { id, rel };
  }
  async rename(id, name) {
    const rel = this.relOf(id); if (!rel || leaf(rel) === safe(name)) return rel;
    const have = await fsp.readdir(this.abs(dirOf(rel))).catch(() => []), to = join(dirOf(rel), free(safe(name), new Set(have.map(low).filter((x) => x !== low(leaf(rel))))));
    await fsp.rename(this.abs(rel), this.abs(to));
    if (this.base.local[id]) this.base.local[id] = to; else this.renamed(id, to); this.save(); return to;
  }
  /** Renamed without the box: remembered as "to be renamed", with the content the box knows. */
  renamed(id, to) { const b = this.base.files[id]; if (b) { (this.base.names = this.base.names || {})[id] = to; } }
  /** An editor wrote on top of this content of the box (it may be newer than the one that came here). */
  wrote(id, sha) { const b = this.base.files[id]; if (b && sha && sha !== b.sha) { b.from = sha; this.save(); } }
  /** Has anything changed here that the box does not know? */
  async waits() { return (await this.list()).files.filter((f) => f.wait).length; }
  stop() { this.stopped = true; clearTimeout(this.timer); }
}

module.exports = { Sync, Offline, Conflict, safe, free, sha, shaFile, OFFICE, MARK, leaf, dirOf, inside, low };
