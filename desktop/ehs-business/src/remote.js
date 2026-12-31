// The box, as the sync sees it: a few calls over the pages' own API, with the sign-in of the app's window.
'use strict';
const fs = require('fs');
const crypto = require('crypto');
const { Offline, Conflict } = require('./sync');

const API = '/api/v1/files/';

class Remote {
  /** net(url, options) → a fetch answer. base() → the address in use now ('' = away). token() → the csrf cookie. */
  constructor({ net, base, token }) { Object.assign(this, { net, base, token }); this.line = new AbortController(); }

  /** The line changed: what still waits on the old one ends now. */
  cut() { this.line.abort(); this.line = new AbortController(); }

  async call(path, { method = 'GET', json, form, body, raw } = {}) {
    const b = this.base(); if (!b) throw new Offline('away');
    const headers = { Accept: 'application/json', 'X-Requested-With': 'fetch', Referer: b + '/files/', Origin: b };
    if (method !== 'GET') headers['X-CSRFToken'] = await this.token();
    if (json) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(json); } else if (form) { headers['Content-Type'] = 'application/x-www-form-urlencoded'; body = new URLSearchParams(form).toString(); }
    let r;
    try { r = await this.net(b + path, { method, headers, body, cache: 'no-store', redirect: 'manual', signal: AbortSignal.any([this.line.signal, AbortSignal.timeout(raw || method === 'PUT' ? 1800e3 : 60e3)]) }); } catch (e) { throw new Offline(e.message); }
    if (r.status >= 502 && r.status <= 504) throw new Offline(`HTTP ${r.status}`);
    if (r.status === 401 || (r.status >= 300 && r.status < 400) || r.type === 'opaqueredirect') { this.out = true; throw new Offline('Signed out'); }
    this.out = false;
    if (raw && r.ok) return r;
    let d; try { d = await r.json(); } catch (e) { if (r.ok) throw new Offline('The answer broke off.'); d = {}; }
    if (r.status === 409) throw new Conflict(d.error || 'Changed meanwhile.');
    if (!r.ok) throw new Error(d.error || `The box said no (${r.status}).`);
    return d;
  }

  tree() { return this.call('/files/apps/tree/'); }

  /** → sha256 of what was written */
  async download(id, to) {
    const r = await this.call(`${API}files/${id}/content`, { raw: true }), h = crypto.createHash('sha256'), out = fs.createWriteStream(to);
    try {
      for await (const chunk of r.body) { const c = Buffer.from(chunk); h.update(c); if (!out.write(c)) await new Promise((ok, no) => { out.once('drain', ok); out.once('error', no); }); }
    } catch (e) { out.destroy(); if (e.code && /^E/.test(e.code)) throw e; throw new Offline(e.message); }
    await new Promise((ok, no) => { out.once('error', no); out.end(ok); });
    return h.digest('hex');
  }

  /** A new file, or a new version of one. → {id, name, version}, or null when it changed on the disk while it was read. */
  async upload({ folder, replace, was, name, path, size, sha, mtime }) {
    const start = await this.call(API + 'uploads', { method: 'POST', json: { name, size, sha256: sha, folder, replace, was, mtime: Math.floor(mtime / 1000) } });
    if (start.file) return start.file;
    const id = start.upload.id, step = Math.min(start.upload.chunk || 8 << 20, 8 << 20), fd = await fs.promises.open(path, 'r');
    try {
      for (let at = 0; at < size;) {
        const buf = Buffer.alloc(Math.min(step, size - at)), { bytesRead } = await fd.read(buf, 0, buf.length, at);
        if (bytesRead < buf.length) return await this.cancel(id);
        at = (await this.call(`${API}uploads/${id}?offset=${at}`, { method: 'PUT', body: buf })).received;
      }
    } finally { await fd.close(); }
    const s = await fs.promises.stat(path); if (s.size !== size || s.mtimeMs !== mtime) return this.cancel(id);
    let f = await this.call(`${API}uploads/${id}/finish`, { method: 'POST', json: {} });
    while (f.upload && f.upload.state === 'processing') { await new Promise((ok) => setTimeout(ok, 1500)); f = await this.call(`${API}uploads/${id}`); }
    if (f.upload && f.upload.state === 'failed') throw new Error(f.upload.error || 'The box could not keep it.');
    return f.file || f.upload.file;
  }
  async cancel(id) { await this.call(`${API}uploads/${id}`, { method: 'DELETE' }).catch(() => {}); return null; }

  async mkdir(parent, name) { return (await this.call(API + 'folders', { method: 'POST', json: { parent, name } })).folder; }
  async file(id, d) { return (await this.call(`${API}files/${id}/action`, { method: 'POST', json: d })).file; }
  folder(id, d) { return this.call(`${API}folders/${id}/action`, { method: 'POST', json: d }); }
  async saveOffice(id, content, was) { const d = await this.call(`/files/office/api/${id}/`, { method: 'POST', json: { content, was } }); return { id, name: d.file.name, version: d.rev, dir: d.file.folder, sha: d.file.sha || '' }; }
  async newOffice(folder, file, content, made = () => {}) {
    const dot = file.lastIndexOf('.'), kind = { ehdoc: 'doc', ehsheet: 'sheet', ehslides: 'slides', ehdesign: 'design' }[file.slice(dot + 1).toLowerCase()];
    const d = await this.call('/files/office/api/new/', { method: 'POST', json: { kind, folder, name: file.slice(0, dot) } });
    made(d.file.id); return { ...(await this.saveOffice(d.file.id, content)), dir: folder };
  }
}

module.exports = { Remote };
