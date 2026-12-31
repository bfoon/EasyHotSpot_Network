// The kit: the editors' pages and scripts, fetched while the box is there, so that they open without it.
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const TYPE = { js: 'text/javascript; charset=utf-8', css: 'text/css; charset=utf-8', svg: 'image/svg+xml', woff2: 'font/woff2', woff: 'font/woff', ttf: 'font/ttf', png: 'image/png', webp: 'image/webp', jpg: 'image/jpeg', json: 'application/json' };
const nameOf = (p) => crypto.createHash('sha1').update(p).digest('hex') + path.extname(p);

class Kit {
  constructor(dir) { this.dir = dir; this.x = { pages: {}, static: {}, new: {}, data: null }; try { Object.assign(this.x, JSON.parse(fs.readFileSync(path.join(dir, 'kit.json'), 'utf8'))); } catch { /* not fetched yet */ } }
  get ready() { return !!this.x.at; }
  save() { fs.mkdirSync(this.dir, { recursive: true }); const f = path.join(this.dir, 'kit.json'); fs.writeFileSync(f + '.tmp', JSON.stringify(this.x), { mode: 0o600 }); fs.renameSync(f + '.tmp', f); }
  put(data) { this.x.data = data; this.save(); }
  data() { return this.x.data; }
  page(p) { return this.x.pages[p] || ''; }
  new(kind, t) { const k = this.x.new[kind]; return k && (k[t] || k.blank) || null; }
  boot(p) { const m = /<script id="oxBoot" type="application\/json">([\s\S]*?)<\/script>/.exec(this.page(p)); try { return m ? JSON.parse(m[1]) : null; } catch { return null; } }
  static(p) { p = p.replace(/[?#].*/, ''); if (!this.x.static[p]) return null; try { return new Response(fs.readFileSync(path.join(this.dir, nameOf(p))), { headers: { 'Content-Type': TYPE[path.extname(p).slice(1)] || 'application/octet-stream', 'Cache-Control': 'no-cache' } }); } catch { return null; } }

  /** get(path, how) → text, json or buffer. Only what changed is fetched. It goes on where it broke off, and the pages change only when all their scripts are here. */
  async update(get, on = () => {}) {
    const k = await get('/files/apps/kit/', 'json'), pages = {}, todo = k.static.filter(([p, t]) => this.x.static[p] !== t || !fs.existsSync(path.join(this.dir, nameOf(p)))); let n = 0;
    fs.mkdirSync(this.dir, { recursive: true });
    for (const p of k.pages) { const t = await get(p, 'text'); if (!/<script id="(suiteBoot|oxBoot)"/.test(t)) throw new Error(`Not the page I asked for: ${p}`); pages[p] = t; }
    const q = [...todo], lost = new Set(); let bad = null;
    await Promise.all(Array.from({ length: 6 }, async () => { while (q.length && !bad) { const [p, tag] = q.shift(); try { const b = await get(p, 'buffer'), f = path.join(this.dir, nameOf(p)); fs.writeFileSync(f + '.tmp', b); fs.renameSync(f + '.tmp', f); this.x.static[p] = tag; on(++n, todo.length); } catch (e) { if (/\((403|404)\)/.test(e.message)) lost.add(p); else bad = e; } } }));
    if (bad) { this.save(); throw bad; }
    const now = Object.fromEntries(k.static.filter(([p]) => !lost.has(p))); for (const p of Object.keys(this.x.static)) if (!now[p]) fs.rmSync(path.join(this.dir, nameOf(p)), { force: true });
    Object.assign(this.x, { pages, static: now, new: k.new, at: Date.now() }); this.save(); return todo.length;
  }
}

module.exports = { Kit };
