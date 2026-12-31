// The editor without the box: the same small API as apps/ide/views.py, answered from the project's folder on this computer.
'use strict';
const path = require('path');
const { sha, isText, wrong } = require('./folder');

const IMG = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', ico: 'image/x-icon', avif: 'image/avif' }, MIME = { ...IMG, svg: 'image/svg+xml', html: 'text/html; charset=utf-8', htm: 'text/html; charset=utf-8', css: 'text/css; charset=utf-8', js: 'text/javascript; charset=utf-8', mjs: 'text/javascript; charset=utf-8', json: 'application/json; charset=utf-8', txt: 'text/plain; charset=utf-8', md: 'text/plain; charset=utf-8', woff2: 'font/woff2', woff: 'font/woff', ttf: 'font/ttf', mp4: 'video/mp4', webm: 'video/webm', mp3: 'audio/mpeg', wav: 'audio/wav', wasm: 'application/wasm', pdf: 'application/pdf', xml: 'text/xml; charset=utf-8' };
const ext = (p) => { const n = p.slice(p.lastIndexOf('/') + 1); return n.includes('.') ? n.slice(n.lastIndexOf('.') + 1).toLowerCase() : ''; }, EASY = 'Easy thinks in the box, and the box is away. He is there again when it is back.', NEEDS = 'This needs the box, and it does not answer now.';
const script = (d) => JSON.stringify(d).replace(/[<>&\u2028\u2029]/g, (c) => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0')), SECRET = /(^|\/)(\.env[^/]*|[^/]*\.(pem|key|p12|pfx|sqlite3?|db)|id_(rsa|ed25519)[^/]*)$/i, LIBS = /\.(min\.(js|css)|map|lock|svg|png|jpe?g|gif|webp|ico|woff2?|ttf|pdf|zip|gz|mp[34]|sqlite3?|db|po|mo)$|(^|\/)(vendor|dist|build)\//;

class Local {
  /** kit: kit.js. projects: Map(name → Folder). changed(name): something was written. */
  constructor({ kit, projects = new Map(), changed = () => {} }) { Object.assign(this, { kit, projects, changed }); this.rx = {}; }
  json(d, status = 200) { return new Response(JSON.stringify(d), { status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } }); }
  page(t, status = 200, h = {}) { return new Response(t, { status, headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', ...h } }); }
  no(req) { return /text\/html/.test(req.headers.get('accept') || '') && req.method === 'GET' ? this.page(require('fs').readFileSync(path.join(__dirname, 'pages', 'away.html'), 'utf8')) : this.json({ error: NEEDS, offline: true }, 503); }

  async handle(req) {
    const u = new URL(req.url); let p, m; try { p = decodeURIComponent(u.pathname); } catch { return this.no(req); }
    if (p.startsWith('/static/')) return this.kit.static(p) || new Response('', { status: 404 });
    if ((m = /^\/ide\/site\/here~([a-z0-9][a-z0-9._-]{0,59})\/(.*)$/.exec(p)) && this.projects.has(m[1])) return this.site(this.projects.get(m[1]), m[2]);
    if ((m = /^\/ide\/site\/([A-Za-z0-9_-]{8,})~[^/]*\/(.*)$/.exec(p))) for (const [n, f] of this.projects) if (this.kit.page(n).includes(`/ide/site/${m[1]}~`)) return this.site(f, m[2]);          // a page that was open before the line broke
    if ((m = /^\/ide\/([a-z0-9][a-z0-9._-]{0,59})\/$/.exec(p)) && req.method === 'GET') return (this.projects.has(m[1]) && await this.shell(m[1])) || this.no(req);
    if (!(m = /^\/ide\/([a-z0-9][a-z0-9._-]{0,59})\/api\/([a-z]{2,12})\/$/.exec(p)) || !this.projects.has(m[1])) return this.no(req);
    const f = this.projects.get(m[1]), post = req.method === 'POST', fn = this[(post ? 'p_' : 'g_') + m[2]];
    try { const b = post ? await req.json().catch(() => ({})) : Object.fromEntries(u.searchParams); if (!fn) return this.json({ error: ['ask', 'turn', 'quick', 'job', 'skill'].includes(m[2]) ? EASY : NEEDS, offline: true }, 503); const r = await fn.call(this, f, b); if (post && !['ui', 'outline', 'search', 'check', 'python', 'complete'].includes(m[2])) this.changed(f.name); return this.json(r); } catch (e) {
      if (e.changed) return this.json({ error: e.message, changed: true, text: e.text, sha: e.sha }, 409); return this.json({ error: e.code === 'ENOENT' ? 'That is not there.' : ['EBUSY', 'EPERM', 'EACCES'].includes(e.code) ? 'Another program holds this file.' : e.code === 'ENOSPC' ? 'This computer has no room left.' : e.message }, 400);
    }
  }

  async shell(name) {
    const t = this.kit.page(name), f = this.projects.get(name), m = /<script id="ideBoot" type="application\/json">([\s\S]*?)<\/script>/.exec(t); if (!m) return null; const b = JSON.parse(m[1]), g = f.s.git;
    const boot = { ...b, offline: true, outside: false, light: true, docker: '', ui: { ...b.ui, ...f.s.ui }, tabs: [], live: { apps: [], others: [] }, stream: { ...b.stream, on: false, state: 'off', marks: [], why: '' }, skills: 0, site: `/ide/site/here~${name}/`, branch: g ? g.branch : b.branch, ai: { ...b.ai, crew: [], where: '', why: EASY, typing: '', typing_why: EASY } };
    return this.page(t.slice(0, m.index) + `<script id="ideBoot" type="application/json">${script(boot)}</script>` + t.slice(m.index + m[0].length));
  }

  // ------------------------------------------------------------------ reading
  async g_tree(f) { const { files, dirs } = await f.scan(), out = {}, at = {}; for (const [p, x] of files) { out[p] = x.size; at[p] = x.mtime; } return { files: out, dirs, full: false, at: files.size <= 6000 ? at : {} }; }
  async g_file(f, b) {
    const d = await f.read(b.path), e = ext(b.path); if (d.length > 1.5e6) return { kind: 'large', size: d.length }; const r = { size: d.length, sha: sha(d) };
    if (IMG[e]) return { ...r, kind: 'image', url: `data:${IMG[e]};base64,${d.toString('base64')}` }; return isText(d) ? { ...r, kind: 'text', text: d.toString() } : { ...r, kind: 'binary' };
  }
  async texts(f, keep) { const out = []; for (const [p, x] of (await f.scan()).files) if (x.size < 4e5 && !LIBS.test(p) && keep(p) && out.length < 4000) { const d = await f.read(p).catch(() => null); if (d && !d.subarray(0, 8000).includes(0)) out.push([p, d.toString()]); } return out; }
  async g_texts(f) { let n = 0; return { files: Object.fromEntries((await this.texts(f, (p) => /\.([mc]?[jt]sx?)$|(^|\/)(ts|js)config\.json$/.test(p))).filter(([, t]) => t.length < 12e4 && (n += t.length) < 2.5e6).slice(0, 300)) }; }
  g_git(f) { return f.status(); }
  g_original(f, b) { const h = f.head(b.path); if (h === null) throw new Error('The box has the committed text of this file.'); return { text: h ? (f.kept(h) || '').toString() : '' }; }
  g_branches(f) { const b = f.s.git ? f.s.git.branch : ''; return { branches: b ? [b] : [], main: (f.s.git || {}).main || 'main' }; }
  g_log(f) { return { commits: [...f.s.commits.map((c) => ({ sha: 'waits', who: 'You, on this computer', at: c.at, text: c.message.split('\n')[0] })).reverse(), ...f.s.log] }; }
  g_versions(f, b) { return { rows: f.s.rows.filter((r) => (b.path ? r.path === b.path : r.by !== 'before')).slice(-300).reverse().map((r) => ({ id: r.id, path: r.path, sha: r.sha, size: r.size, by: r.by === 'you' || r.by === 'both' ? 'you' : r.by === 'before' ? 'before' : 'outside', at: r.at, what: r.by === 'box' ? 'came from the box' : r.by === 'both' ? 'both changes together' : '' })) }; }
  g_version(f, b) { const r = f.s.rows.find((x) => x.id === +b.id); if (!r) throw new Error('This version is not kept any more.'); return { text: r.sha ? (f.kept(r.sha) || '').toString() : '', gone: !r.sha, path: r.path }; }
  g_turns() { return { turns: [] }; } g_live() { return { apps: [], others: [] }; } g_tick() { return { apps: [] }; } g_skills() { return { rows: [], learn: false, learning: false, note: EASY }; }
  g_scan(f) { const m = /<script id="ideBoot" type="application\/json">([\s\S]*?)<\/script>/.exec(this.kit.page(f.name)); return { scan: m ? JSON.parse(m[1]).scan : { tool: '', groups: [], scripts: [], wants: [] } }; }
  g_flow(f, b) { const m = /<script id="ideBoot" type="application\/json">([\s\S]*?)<\/script>/.exec(this.kit.page(f.name)), s = m ? JSON.parse(m[1]).stream : {}; return { stream: { ...s, on: false, state: 'off', marks: [], why: '' }, skills: 0, learning: false, ...(b.all ? { apps: [], tests: [] } : {}) }; }

  names(text, p) {
    const e = ext(p), k = this.kit.x.same[e] || e, src = this.kit.x.names[k]; if (!src) return []; if (!(k in this.rx)) try { this.rx[k] = new RegExp(src.replace(/\(\?P</g, '(?<').replace('(?i)', ''), src.includes('(?i)') ? 'i' : ''); } catch { this.rx[k] = null; }
    const out = []; if (this.rx[k]) text.split('\n', 20000).forEach((l, i) => { const m = this.rx[k].exec(l.slice(0, 400)), g = m && m.groups, n = g && (g.n || g.m); if (n && !/^(if|for|while|switch|return|catch)$/.test(n)) out.push({ n: n.slice(0, 120), k: g.k || '', line: i + 1, deep: Math.floor((g.i || '').length / 4) }); }); return out;
  }
  async g_symbols(f, b) { const q = (b.q || '').toLowerCase(), hit = []; for (const [p, t] of await this.texts(f, (x) => !/\.(md|s?css|html?)$/.test(x))) for (const n of this.names(t, p)) { const l = n.n.toLowerCase(); if (l.includes(q)) hit.push([l !== q, !l.startsWith(q), l.length, { ...n, path: p }]); } return { rows: hit.sort((a, c) => a[0] - c[0] || a[1] - c[1] || a[2] - c[2]).slice(0, 80).map((h) => h[3]) }; }
  p_outline(f, b) { return { rows: this.names(String(b.text).slice(0, 6e5), String(b.path)) }; }
  rxOf(b, flags) { try { return new RegExp((b.word ? '\\b' : '') + (b.regex ? `(?:${b.q})` : String(b.q).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) + (b.word ? '\\b' : ''), flags + (b.case ? '' : 'i')); } catch { throw new Error('This pattern does not work.'); } }
  async p_search(f, b) {
    if (!b.q) return { files: [], n: 0, more: false }; const rx = this.rxOf(b, ''), where = String(b.where || '').split(/[,\s]+/).filter(Boolean).map((w) => (/[*?]/.test(w) ? new RegExp(`(^|/)${w.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*\*?/g, '.*').replace(/\?/g, '.')}$`) : { test: (p) => p === w.replace(/^\/|\/$/g, '') || p.startsWith(w.replace(/^\/|\/$/g, '') + '/') })), files = []; let n = 0;
    for (const [p, t] of await this.texts(f, (x) => !where.length || where.some((w) => w.test(x)))) { const hits = []; t.split('\n').forEach((l, i) => { const m = rx.exec(l.length > 4000 ? l.slice(0, 4000) : l); if (m) { n++; if (n <= 2000 && hits.length < 200) hits.push([i + 1, l.slice(0, 400), m.index + 1]); } }); if (hits.length) files.push({ path: p, hits }); } return { files, n, more: n > 2000 };
  }

  // ------------------------------------------------------------------ writing
  async p_save(f, b) { return { sha: await f.write(b.path, Buffer.from(String(b.text)), b.base) }; }
  async p_new(f, b) { const p = String(b.path).split(/[\\/]/).filter(Boolean).join('/'), w = wrong(p); if (w) throw new Error(w); if (b.dir) { await f.mkdir(p); return { ok: true }; } if ((await f.scan()).files.has(p)) throw new Error(`${p} exists already.`); return { sha: await f.write(p, Buffer.from(String(b.text || '')), '') }; }
  async p_upload(f, b) { const d = Buffer.from(b.data, 'base64'); if (d.length > 5e6) throw new Error('Files up to 5 MB can be dropped here.'); await f.write(b.path, d); return { ok: true }; }
  async p_move(f, b) { await f.move(b.from, String(b.to).split(/[\\/]/).filter(Boolean).join('/')); return { ok: true }; }
  async p_delete(f, b) { await f.remove(b.path); return { ok: true }; }
  async p_replace(f, b) { const rx = this.rxOf(b, 'gm'); let n = 0, k = 0; for (const p of (b.paths || []).slice(0, 500)) { const t = (await f.read(p)).toString(); let m = 0; const t2 = t.replace(rx, (...a) => { m++; return b.regex ? String(b.new).replace(/\\(\d)/g, (_x, i) => a[+i] ?? '') : String(b.new); }); if (m) { await f.write(p, Buffer.from(t2)); n += m; k++; } } return { n, files: k }; }
  async p_restore(f, b) { const v = this.g_version(f, b); if (v.gone) throw new Error('In this version the file was not there.'); return { sha: await f.write(v.path, Buffer.from(v.text)), path: v.path }; }
  async p_commit(f, b) { return { sha: await f.commit(b.message, b.paths || []) }; }
  async p_git(f, b) {
    if (b.do === 'discard') { for (const p of b.paths || []) { const g = this.g_original(f, { path: p }), h = f.head(p); if (h) await f.write(p, Buffer.from(g.text)); else await f.remove(p); } return { ok: true }; }
    if (b.do === 'send') return { note: 'Your commits go to the box when it is back.' }; throw new Error('Other branches, and what others did, come from the box. It is away now.');
  }
  p_ui(f, b) { if (b.ui && typeof b.ui === 'object') { f.s.ui = { ...f.s.ui, ...b.ui }; f.save(); } return { ok: true }; }
  p_check(f, b) { const marks = []; if (ext(String(b.path)) === 'json' && !/(tsconfig|jsconfig|settings)\.json$/.test(b.path)) try { JSON.parse(b.text || 'null'); } catch (e) { const at = /position (\d+)/.exec(e.message), l = at ? b.text.slice(0, +at[1]).split('\n') : ['']; marks.push({ line: l.length, col: l.at(-1).length + 1, end: 0, sev: 'error', msg: e.message, src: 'JSON', how: '' }); } return { marks }; }
  p_python() { return { off: true }; } p_complete() { return { text: '' }; }

  // ------------------------------------------------------------------ the project's own pages, shut away as in the box
  async site(f, rest) {
    rest = rest.replace(/^\/+|\/+$/g, ''); let d = null, at = ''; for (const p of [...(rest ? [rest] : []), `${rest}/index.html`.replace(/^\//, ''), ...(rest ? [rest + '.html'] : []), ...['public', 'dist', 'www', 'docs'].map((x) => `${x}/${rest || 'index.html'}`)]) { if (wrong(p) || SECRET.test(p)) continue; try { d = await f.read(p); at = p; break; } catch { /* the next */ } }
    const H = { 'Content-Security-Policy': 'sandbox allow-scripts allow-forms allow-modals allow-popups', 'Access-Control-Allow-Origin': '*', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer' };
    if (!d) return this.page('<!doctype html><meta charset=utf-8><style>body{font:16px system-ui;display:grid;place-items:center;min-height:90vh;color:#567;background:#f6faf8}</style><p>There is no page here yet.', 404, H); const type = MIME[ext(at)] || 'application/octet-stream';
    if (type.startsWith('text/html')) { let t = d.toString(); const m = /<head[^>]*>|<html[^>]*>|<!doctype[^>]*>/i.exec(t), i = m ? m.index + m[0].length : 0; t = t.slice(0, i) + '<script src="/static/ide/inspect.js"></script>' + t.slice(i); d = t.replace(/<script(?=[^>]*\ssrc\s*=\s*["'](?!https?:|\/\/|\/static\/ide\/))(?![^>]*\scrossorigin)/gi, '<script crossorigin="anonymous"'); }
    return new Response(d, { headers: { ...H, 'Content-Type': type } });
  }
}

module.exports = { Local, ext };
