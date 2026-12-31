// The editor itself, fetched while the box is there, so that it opens without it: its scripts, and the page of each project.
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const TYPE = { js: 'text/javascript; charset=utf-8', css: 'text/css; charset=utf-8', svg: 'image/svg+xml', woff2: 'font/woff2', woff: 'font/woff', ttf: 'font/ttf', png: 'image/png', webp: 'image/webp', jpg: 'image/jpeg', json: 'application/json' };
const nameOf = (p) => crypto.createHash('sha1').update(p).digest('hex') + path.extname(p);

class Kit {
  constructor(dir) { this.dir = dir; this.x = { static: {}, pages: {}, names: {}, same: {}, data: null }; try { Object.assign(this.x, JSON.parse(fs.readFileSync(path.join(dir, 'kit.json'), 'utf8'))); } catch { /* not fetched yet */ } }
  save() { fs.mkdirSync(this.dir, { recursive: true }); const f = path.join(this.dir, 'kit.json'); fs.writeFileSync(f + '.tmp', JSON.stringify(this.x), { mode: 0o600 }); fs.renameSync(f + '.tmp', f); }
  put(data) { this.x.data = data; this.save(); }
  data() { return this.x.data; }
  page(name) { return this.x.pages[name] || ''; }
  setPage(name, t) { if (/<script id="ideBoot"/.test(t)) { this.x.pages[name] = t; this.save(); return true; } return false; }
  static(p) { if (!this.x.static[p]) return null; try { return new Response(fs.readFileSync(path.join(this.dir, nameOf(p))), { headers: { 'Content-Type': TYPE[path.extname(p).slice(1)] || 'application/octet-stream', 'Cache-Control': 'no-cache' } }); } catch { return null; } }

  /** get(path, 'json' or 'buffer'). Only what changed is fetched, and a broken-off one goes on where it was. */
  async update(get, on = () => {}) {
    const k = await get('/ide/-/kit/', 'json'), q = k.static.filter(([p, t]) => this.x.static[p] !== t || !fs.existsSync(path.join(this.dir, nameOf(p)))), all = q.length, lost = new Set(); let n = 0, bad = null; fs.mkdirSync(this.dir, { recursive: true });
    await Promise.all(Array.from({ length: 4 }, async () => { while (q.length && !bad) { const [p, tag] = q.shift(); try { const b = await get(p, 'buffer'), f = path.join(this.dir, nameOf(p)); fs.writeFileSync(f + '.tmp', b); fs.renameSync(f + '.tmp', f); this.x.static[p] = tag; on(++n, all); } catch (e) { if (/\((403|404)\)/.test(e.message)) lost.add(p); else bad = e; } } }));
    if (bad) { this.save(); throw bad; }
    const now = Object.fromEntries(k.static.filter(([p]) => !lost.has(p))); for (const p of Object.keys(this.x.static)) if (!now[p]) fs.rmSync(path.join(this.dir, nameOf(p)), { force: true });
    Object.assign(this.x, { static: now, names: k.names, same: k.same, at: Date.now() }); this.save(); return all;
  }
}

module.exports = { Kit };
