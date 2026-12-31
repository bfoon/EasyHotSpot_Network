// The office without the box: answers what the pages ask, from the files on this computer.
//
// While the box can be reached none of this runs: the pages talk to the box itself. When it cannot, main.js puts this in its place, at the
// same address: the editors come from the kit (their pages and scripts, fetched while the box was there), their files from the folder that
// sync.js keeps. What needs the box (chat, approvals, the shop, Word and PDF downloads…) says so, plainly.
'use strict';
const fs = require('fs');
const fsp = fs.promises;
const path = require('path');
const crypto = require('crypto');
const { Readable } = require('stream');
const { leaf, dirOf, OFFICE } = require('./sync');

const KIND = { ehdoc: 'doc', ehsheet: 'sheet', ehslides: 'slides', ehdesign: 'design' }, EXT = { doc: 'ehdoc', sheet: 'ehsheet', slides: 'ehslides', design: 'ehdesign' };
const ICON = { doc: 'docs', sheet: 'sheets', slides: 'slides', design: 'studio' }, PLAIN = { doc: 'Document', sheet: 'Spreadsheet', slides: 'Presentation', design: 'Design' };
const MIME = { pdf: 'application/pdf', png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', bmp: 'image/bmp', svg: 'image/svg+xml', mp4: 'video/mp4', webm: 'video/webm', mov: 'video/quicktime', m4v: 'video/mp4', mp3: 'audio/mpeg', wav: 'audio/wav', ogg: 'audio/ogg', m4a: 'audio/mp4',
  txt: 'text/plain; charset=utf-8', md: 'text/plain; charset=utf-8', csv: 'text/plain; charset=utf-8', log: 'text/plain; charset=utf-8', json: 'text/plain; charset=utf-8', js: 'text/javascript; charset=utf-8', css: 'text/css; charset=utf-8', woff2: 'font/woff2', woff: 'font/woff', ttf: 'font/ttf', html: 'text/plain; charset=utf-8' };
const GROUP = { image: /^(png|jpe?g|gif|webp|bmp|svg)$/, video: /^(mp4|webm|mov|m4v)$/, audio: /^(mp3|wav|ogg|m4a)$/, pdf: /^pdf$/, text: /^(txt|md|csv|log|json|html|js|css)$/, sheet: /^(xlsx?|ods|tsv)$/, doc: /^(docx?|odt|rtf)$/, slides: /^(pptx?|odp)$/, archive: /^(zip|7z|rar|gz|tar)$/ };
const RUNS = /\.(exe|msi|bat|cmd|com|scr|pif|ps1|vbs|vbe|jse?|wsf|wsh|hta|lnk|reg|jar|sh|bash|run|desktop|appimage|deb|rpm|py|pl|cpl|msc|url)$/i;      // shown in its folder, never started from here
const OFF_OK = new Set(['files', 'docs', 'sheets', 'slides', 'studio']);
const ext = (n) => (n.includes('.') ? n.slice(n.lastIndexOf('.') + 1).toLowerCase() : '');
const group = (n) => Object.keys(GROUP).find((k) => GROUP[k].test(ext(n))) || 'other';
const iconOf = (n) => { const k = KIND[ext(n)]; return k ? ICON[k] : { pdf: 'pdf', image: 'image', video: 'video', doc: 'docs', sheet: 'sheets', slides: 'slides' }[group(n)] || 'file'; };
const script = (d) => JSON.stringify(d).replace(/[<>&\u2028\u2029]/g, (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));
const html = (t) => String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const NEEDS = 'This needs the box, and it does not answer now. Your files here go on working.';

class Local {
  /** sync: the folder, or null when nothing is kept here. kit: kit.js. seen(): {id: when} what was opened here. act: {open, show, trash} */
  constructor({ sync, kit, seen = () => ({}), act = {} }) { Object.assign(this, { sync, kit, seen, act }); this.touched = new Set(); }

  json(d, status = 200) { return new Response(JSON.stringify(d), { status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } }); }
  page(text, status = 200) { return new Response(text, { status, headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' } }); }
  go(to) { return new Response(null, { status: 303, headers: { Location: to } }); }
  own(name, data, status) { return this.page(fs.readFileSync(path.join(__dirname, 'pages', `${name}.html`), 'utf8').replace('"@@"', () => script(data)), status); }
  no(req) { const nav = /text\/html/.test(req.headers.get('accept') || ''); return nav && req.method === 'GET' ? this.own('away', {}, 200) : this.json({ ok: false, error: NEEDS, offline: true }, 503); }

  async handle(req) {
    const u = new URL(req.url), p = decodeURIComponent(u.pathname), get = req.method === 'GET' || req.method === 'HEAD'; let m;
    try {
      if (p.startsWith('/static/')) return await this.kit.static(p) || new Response('', { status: 404 });
      if (!this.sync) return this.no(req);
      if (p === '/' || p === '/files/office/') return this.go('/files/apps/');
      if (p.startsWith('/_ehs/')) return await this.mine(p.slice(6), req, u);
      if (get) {
        if (p === '/files/apps/') return this.fill('/files/apps/', { suiteBoot: await this.home() }) || this.no(req);
        if (p === '/files/apps/data/') return this.json(await this.home());
        if (p === '/files/apps/starred/' || p === '/files/apps/shared/') return this.json({ files: [] });
        if ((m = /^\/files\/apps\/(docs|sheets|slides)\/$/.exec(p))) return this.fill(p, { suiteBoot: await this.kindOf(m[1]) }) || this.no(req);
        if (p === '/files/' || p === '/files/office/studio/') return this.own('files', { dir: u.searchParams.get('d') || '', only: p === '/files/' ? '' : 'design' });
        if ((m = /^\/files\/f\/([^/]+)\/$/.exec(p))) { const d = this.sync.base.dirs[m[1]]; return this.go('/files/' + (d ? `?d=${encodeURIComponent(d.rel)}` : '')); }
        if ((m = /^\/files\/(?:office\/(?:doc|sheet|slides|design|open)|apps\/view)\/([^/]+)\/$/.exec(p))) return await this.open(m[1], req);
        if ((m = /^\/api\/v1\/files\/files\/([^/]+)\/(content|thumb)$/.exec(p))) return await this.content(m[1], req, u);
        if (p === '/api/v1/files/search') return this.json(await this.search(u.searchParams.get('q') || ''));
        if (p === '/files/office/api/functions/') return this.json({ ok: true, functions: [] });
        if (p === '/files/office/api/files/') return this.json(await this.pick(u));
        if ((m = /^\/files\/office\/api\/([^/]+)\/$/.exec(p))) { const rel = this.sync.relOf(m[1]); return rel ? this.json({ ok: true, file: this.info(m[1], rel), content: await this.read(rel) }) : this.no(req); }
      } else if (req.method === 'POST') {
        if (p === '/files/office/api/new/') return await this.fresh(req);
        if (p === '/files/office/api/image/') return await this.take(req, 'image', 'Pictures in documents');
        if (p === '/files/office/api/upload/') return await this.take(req, 'file', '');
        if ((m = /^\/files\/office\/api\/([^/]+)\/$/.exec(p)) && this.sync.placeOf(m[1])) return await this.save(m[1], await req.json(), req.headers.get('x-ehs-sha') || '');
      }
      return this.no(req);
    } catch (e) { return this.json({ ok: false, error: e.code === 'ENOSPC' ? 'This computer has no room left.' : e.code === 'EBUSY' || e.code === 'EPERM' ? 'The file is open in another program.' : e.message }, 500); }
  }

  /** A page of the kit with other data in it. */
  fill(p, data, more = (t) => t) {
    let t = this.kit.page(p); if (!t) return null;
    for (const [id, d] of Object.entries(data)) t = t.replace(new RegExp(`(<script id="${id}" type="application/json">)[\\s\\S]*?(</script>)`), (_a, x, y) => x + script(d) + y);
    return this.page(more(t));
  }

  main() { const b = this.sync.base, me = Object.values(b.dirs).filter((d) => !d.parent); return (me.find((d) => d.name === 'My files') || me[0] || { rel: 'My files' }).rel; }
  info(id, rel) {
    const b = this.sync.base.files[id], top = Object.entries(this.sync.base.dirs).find(([, d]) => d.rel === dirOf(rel));
    return { id, name: leaf(rel), kind: group(rel), rev: b ? b.ver : 1, sha: b ? b.from || b.sha : '', folder: top ? top[0] : '', url: this.url(id, rel), can_edit: true, updated: new Date().toISOString() };
  }
  url(id, rel) { const k = KIND[ext(rel)]; return k ? `/files/office/${k}/${id}/` : `/files/apps/view/${id}/`; }
  row(f) {
    const seen = this.seen()[f.id] || 0, k = KIND[ext(f.name)], e = ext(f.name);
    return { type: 'file', id: f.id, name: k ? f.name.slice(0, f.name.lastIndexOf('.')) : f.name, icon: iconOf(f.name), url: this.url(f.id, f.rel), where: leaf(f.dir), folder: `/files/?d=${encodeURIComponent(f.dir)}`, at: new Date(Math.max(seen, f.mtime)).toISOString(), changed: f.mtime > seen,
      thumb: GROUP.image.test(e) && f.size < 4e6 ? `/api/v1/files/files/${f.id}/thumb` : '', size: f.size, wait: f.wait, native: !!k, ext: k ? e : '' };
  }
  async rows() { return (await this.sync.list()).files.map((f) => this.row(f)).sort((a, b) => (a.at < b.at ? 1 : -1)); }
  async home() {
    const d = this.kit.data() || { me: { name: '' }, apps: [], space: { used: 0, of: 0 }, box: '' };
    return { ...d, offline: true, todo: [], apps: d.apps.map((a) => ({ ...a, n: 0, off: !OFF_OK.has(a.key) })), recent: (await this.rows()).slice(0, 24) };
  }
  async kindOf(app) { const kind = { docs: 'doc', sheets: 'sheet', slides: 'slides' }[app]; return { app, kind, offline: true, files: (await this.rows()).filter((f) => f.ext === EXT[kind]) }; }
  async search(q) {
    q = q.trim().toLowerCase(); const { files, dirs } = await this.sync.list();
    return { folders: [], files: q ? files.filter((f) => f.name.toLowerCase().includes(q)).slice(0, 40).map((f) => ({ id: f.id, name: f.name, kind: group(f.name), folder_name: leaf(f.dir) })) : [], dirs: dirs.length };
  }
  async pick(u) {
    const q = (u.searchParams.get('q') || '').toLowerCase(), kinds = (u.searchParams.get('kinds') || '').split(',').filter(Boolean);
    return { files: (await this.sync.list()).files.filter((f) => (!kinds.length || kinds.includes(group(f.name))) && f.name.toLowerCase().includes(q)).sort((a, b) => b.mtime - a.mtime).slice(0, 60).map((f) => ({ id: f.id, name: f.name, kind: group(f.name), size: f.size, updated: new Date(f.mtime).toISOString() })) };
  }

  async read(rel) { const t = await fsp.readFile(this.sync.abs(rel), 'utf8'); let d; try { d = JSON.parse(t || '{}'); } catch { throw new Error('This office file is damaged.'); } return d && typeof d === 'object' ? d : {}; }

  async open(id, req) {
    const rel = this.sync.relOf(id); if (!rel) return this.no(req);
    const kind = KIND[ext(rel)], name = leaf(rel), title = kind ? name.slice(0, name.lastIndexOf('.')) : name;
    if (!kind) return this.own('view', { id, name, group: group(name), size: (await fsp.stat(this.sync.abs(rel))).size, runs: RUNS.test(name) });
    const shell = `/files/apps/shell/${kind}/`, boot = this.kit.boot(shell); if (!boot) return this.no(req);
    const content = await this.read(rel), can = this.can(rel);
    return this.fill(shell, { oxBoot: { ...boot, file: { ...this.info(id, rel), can_edit: can }, content, can_edit: can } }, (t) => t.replace('<title>Untitled', () => `<title>${html(title)}`)
      .replace(/(id="oxName" value=")[^"]*/, (_a, x) => x + html(title)).replace('</head>', '<style>#oxExport,#oxEasy,.ox-share a,.ox-crumbs{display:none!important}</style></head>'));
  }
  can(rel) { const b = this.sync.base; return !Object.keys(b.ro || {}).some((id) => b.dirs[id] && rel.startsWith(b.dirs[id].rel + '/')); }

  async save(id, d, on) {
    const s = this.sync; let rel = s.placeOf(id); if (!d.content || typeof d.content !== 'object') throw new Error('Nothing to save.');
    if (!this.can(rel)) return this.json({ ok: false, error: 'You may only read this file.' }, 403);
    if (ext(rel) === 'ehdesign') {                                     // the editor sends only pictures that are new: the others are in the file
      const old = (await this.read(rel).catch(() => ({}))).media || {}, use = JSON.stringify({ ...d.content, media: 0 }), now = d.content.media || {};
      d.content.media = Object.fromEntries(Object.entries({ ...old, ...now }).filter(([k]) => k in now || use.includes(`"${k}"`)));
    }
    s.wrote(this.sync.base.alias[id] || id, on); await s.write(rel, JSON.stringify(d.content)); this.touched.add(id);
    if (d.name) { const n = String(d.name).trim(), e = '.' + ext(rel); if (n && n + e !== leaf(rel) && n !== leaf(rel)) rel = await s.rename(id, n.toLowerCase().endsWith(e) ? n : n + e); }
    this.changed(); const f = this.info(id, rel); return this.json({ ok: true, rev: d.rev || f.rev, file: f });
  }
  changed() { if (this.act.changed) this.act.changed(); }

  async fresh(req) {
    const js = /json/.test(req.headers.get('content-type') || ''), d = js ? await req.json() : Object.fromEntries(new URLSearchParams(await req.text()));
    const kind = d.kind, t = this.kit.new(kind, d.template || 'blank'); if (!t) throw new Error(NEEDS);
    const content = JSON.parse(JSON.stringify(t.content)); if (kind === 'design' && d.w && d.h) Object.assign(content, { w: +d.w, h: +d.h, ...(d.unit ? { unit: d.unit } : {}) });
    const dir = d.folder && this.sync.base.dirs[d.folder] ? this.sync.base.dirs[d.folder].rel : this.clean(d.dir) && this.can(this.clean(d.dir) + '/x') && fs.existsSync(this.sync.abs(this.clean(d.dir))) ? this.clean(d.dir) : this.main();
    const f = await this.sync.create(dir, `${d.name || t.name}.${EXT[kind]}`, JSON.stringify(content)); this.touched.add(f.id); this.changed();
    const url = this.url(f.id, f.rel); return js ? this.json({ ok: true, file: this.info(f.id, f.rel), url }) : this.go(url);
  }

  async take(req, field, sub) {
    const form = await req.formData(), f = form.get(field); if (!f || !f.arrayBuffer) throw new Error('No file.');
    const at = this.clean(form.get('dir')) ? this.clean(form.get('dir')) : this.sync.base.dirs[form.get('folder')] ? this.sync.base.dirs[form.get('folder')].rel : this.main(), dir = sub ? `${this.main()}/${sub}` : at;
    const x = await this.sync.create(dir, f.name || 'picture.png', Buffer.from(await f.arrayBuffer())); this.changed();
    return this.json({ ok: true, id: x.id, url: `/api/v1/files/files/${x.id}/content?inline=1`, file: this.info(x.id, x.rel) });
  }

  async content(id, req, u) {
    const rel = this.sync.relOf(id); if (!rel) return new Response('', { status: 404 });
    const file = this.sync.abs(rel), { size } = await fsp.stat(file), type = MIME[ext(rel)] || 'application/octet-stream', H = { 'Content-Type': type, 'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', ...(type === 'application/pdf' ? {} : { 'Content-Security-Policy': "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:" }) };
    if (u.searchParams.get('inline') !== '1' && !u.pathname.endsWith('/thumb')) H['Content-Disposition'] = `attachment; filename*=UTF-8''${encodeURIComponent(leaf(rel))}`;
    const r = /^bytes=(\d*)-(\d*)$/.exec(req.headers.get('range') || ''); let a = 0, b = size - 1, status = 200;
    if (r && size && (r[1] || r[2])) { a = r[1] ? +r[1] : Math.max(0, size - +r[2]); b = r[1] && r[2] ? Math.min(+r[2], size - 1) : size - 1; if (a > b) return new Response('', { status: 416, headers: { 'Content-Range': `bytes */${size}` } }); status = 206; H['Content-Range'] = `bytes ${a}-${b}/${size}`; }
    H['Content-Length'] = String(size ? b - a + 1 : 0);
    return new Response(size && req.method !== 'HEAD' ? Readable.toWeb(fs.createReadStream(file, { start: a, end: b })) : null, { status, headers: H });
  }

  // ------------------------------------------------------------------ our own Files page
  clean(d) { return String(d || '').split(/[\\/]/).filter((x) => x && x !== '.' && x !== '..').join('/'); }
  async mine(what, req, u) {
    const s = this.sync;
    if (what === 'list' && req.method === 'GET') {
      const dir = this.clean(u.searchParams.get('d')), only = u.searchParams.get('only'), { files, dirs } = await s.list(), here = (x) => x && dirOf(x) === dir;
      return this.json({ dir, folders: only ? [] : dirs.filter((d) => (dir ? here(d) : !d.includes('/'))).map((d) => ({ rel: d, name: leaf(d) })).sort((a, b) => a.name.localeCompare(b.name)), can: !!dir && this.can(dir + '/x'),
        files: files.filter((f) => (only ? KIND[ext(f.name)] === only : f.dir === dir)).map((f) => ({ ...this.row(f), full: f.name })).sort((a, b) => (only ? (a.at < b.at ? 1 : -1) : a.full.localeCompare(b.full))) });
    }
    if (req.method !== 'POST' || req.headers.get('x-requested-with') !== 'fetch') return new Response('', { status: 405 });
    if (what === 'upload') return this.take(req, 'file', '');
    const d = await req.json(), rel = d.id ? s.relOf(d.id) : this.clean(d.dir); if (!rel) throw new Error('It is not on this computer any more.');
    if (what === 'open') return this.json({ ok: true, said: await this.act.open(s.abs(rel), RUNS.test(rel)) });
    if (!this.can(rel + '/x')) return this.json({ ok: false, error: 'You may only read this folder.' }, 403);
    if (what === 'mkdir') { const { free, safe } = require('./sync'); const have = await fsp.readdir(s.abs(rel)); const to = `${rel}/${free(safe(d.name), new Set(have.map((x) => x.normalize('NFC').toLowerCase())))}`; await fsp.mkdir(s.abs(to)); this.changed(); return this.json({ ok: true, rel: to }); }
    if (what === 'rename' && d.id) { const old = ext(rel); let n = String(d.name || '').trim(); if (!n) throw new Error('It needs a name.'); if (OFFICE.test(rel) && ext(n) !== old) n += '.' + old; await s.rename(d.id, n); this.changed(); return this.json({ ok: true }); }
    if (what === 'trash' && d.id) { await this.act.trash(s.abs(rel)); this.changed(); return this.json({ ok: true }); }
    return new Response('', { status: 404 });
  }
}

module.exports = { Local, group, ext, RUNS, id: () => crypto.randomUUID() };
