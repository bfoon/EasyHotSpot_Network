// The box, as this program asks it: over the pages' own API, with the sign-in of the window.
'use strict';
const { Offline } = require('./folder');

class Wire {
  /** net(url, options) → a fetch answer. base() → the address in use now ('' = away). token() → the csrf cookie. */
  constructor({ net, base, token }) { Object.assign(this, { net, base, token }); this.line = new AbortController(); }
  /** The line changed: what still waits on the old one ends now. */
  cut() { this.line.abort(); this.line = new AbortController(); }
  async call(path, { method = 'GET', json, form, raw } = {}) {
    const b = this.base(); if (!b) throw new Offline('away'); const headers = { Accept: 'application/json', 'X-Requested-With': 'fetch', Referer: b + '/ide/', Origin: b }; let body, r;
    if (method !== 'GET') headers['X-CSRFToken'] = await this.token(); if (json) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(json); } else if (form) { headers['Content-Type'] = 'application/x-www-form-urlencoded'; body = new URLSearchParams(form).toString(); }
    try { r = await this.net(b + path, { method, headers, body, cache: 'no-store', redirect: 'manual', signal: AbortSignal.any([this.line.signal, AbortSignal.timeout(180e3)]) }); } catch (e) { throw new Offline(e.message); }
    if (r.status >= 502 && r.status <= 504) throw new Offline(`HTTP ${r.status}`); if (r.status === 401 || (r.status >= 300 && r.status < 400) || r.type === 'opaqueredirect') { this.out = true; throw new Offline('Signed out'); }
    this.out = false; if (raw && r.ok) return r; let d; try { d = await r.json(); } catch { if (r.ok) throw new Offline('The answer broke off.'); d = {}; }
    if (!r.ok) throw Object.assign(new Error(d.error || `The box said no (${r.status}).`), { status: r.status }); return d;
  }
  /** What a folder needs of its project. */
  project(name) {
    const at = (op) => `/ide/${name}/api/${op}/`, post = (op, json) => this.call(at(op), { method: 'POST', json });
    return { have: () => this.call(at('have')), bring: (paths) => post('bring', { paths }), put: (files, gone) => post('put', { files, gone }), commit: (message, paths) => post('commit', { message, paths }), ui: (ui) => post('ui', { ui }) };
  }
}

module.exports = { Wire };
