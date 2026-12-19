// Talking to one box: sign in over HTTPS with its certificate pinned.
//
// The box's certificate is its own (self-signed), so the usual checks can't vouch for it. Instead the app pins it:
// the fingerprint the box announced (discovery / hello) — or the one seen at the first sign-in — must match the
// certificate the HTTPS connection presents, every time. A different certificate later means someone else answers
// at that address: the app refuses and says so (the owner can accept a box that was really reinstalled).
'use strict';
const https = require('https');
const http = require('http');
const crypto = require('crypto');

function fpOf(cert) {
  // Node: getPeerCertificate().raw is the DER; Electron's Certificate has .data (PEM)
  if (cert && cert.raw) return crypto.createHash('sha256').update(cert.raw).digest('hex');
  if (cert && cert.data) {
    const b64 = String(cert.data).replace(/-----[^-]+-----/g, '').replace(/\s+/g, '');
    return crypto.createHash('sha256').update(Buffer.from(b64, 'base64')).digest('hex');
  }
  return '';
}

class PinError extends Error {
  constructor(seen, want) {
    super(`This box's certificate changed (now ${seen.slice(0, 16)}…, expected ${want.slice(0, 16)}…). ` +
          'If it was reinstalled, choose "Trust the new certificate"; otherwise someone else may be answering at this address.');
    this.code = 'PIN_MISMATCH'; this.seen = seen; this.want = want;
  }
}

/**
 * POST JSON to the box. https with the pin when there is one (or a TLS fingerprint known); plain http only when the
 * box has no certificate at all (opts.allowHttp).
 * → {status, json, fp, scheme}
 */
function request(host, path, body, { pin = '', allowHttp = false, timeout = 8000, method = 'POST', port = 443, httpPort = 80 } = {}) {
  const data = body == null ? null : Buffer.from(JSON.stringify(body));
  const headers = { 'User-Agent': 'EHS-Connect', Accept: 'application/json' };
  if (data) { headers['Content-Type'] = 'application/json'; headers['Content-Length'] = data.length; }
  const tryHttps = () => new Promise((resolve, reject) => {
    const req = https.request({ host, port, path, method, headers, timeout, rejectUnauthorized: false, agent: false,
                                servername: /^\d+\.\d+\.\d+\.\d+$/.test(host) ? undefined : host }, (res) => {
      const seen = fpOf(res.socket.getPeerCertificate(true));
      if (pin && seen !== pin) { res.destroy(); return reject(new PinError(seen, pin)); }
      let out = '';
      res.on('error', reject);
      res.setEncoding('utf8');
      res.on('data', (c) => { out += c; });
      res.on('end', () => {
        let json = null;
        try { json = JSON.parse(out); } catch { /* not JSON */ }
        resolve({ status: res.statusCode, json, fp: seen, scheme: 'https' });
      });
    });
    req.on('timeout', () => req.destroy(new Error('The box did not answer in time.')));
    req.on('error', reject);
    // agent:false gives each request a fresh connection. Check before sending credentials.
    req.once('socket', socket => socket.once('secureConnect', () => {
      if (req.destroyed) return;
      const seen = fpOf(socket.getPeerCertificate(true));
      if (!seen || (pin && seen !== pin)) {
        req.destroy(new PinError(seen, pin));
        return;
      }
      req.end(data || undefined);
    }));
  });
  const tryHttp = () => new Promise((resolve, reject) => {
    const req = http.request({ host, port: httpPort, path, method, headers, timeout, agent: false }, (res) => {
      let out = '';
      res.setEncoding('utf8');
      res.on('data', (c) => { out += c; });
      res.on('end', () => {
        let json = null;
        try { json = JSON.parse(out); } catch { /* */ }
        resolve({ status: res.statusCode, json, fp: '', scheme: 'http' });
      });
    });
    req.on('timeout', () => req.destroy(new Error('The box did not answer in time.')));
    req.on('error', reject);
    if (data) req.write(data);
    req.end();
  });
  return tryHttps().catch((e) => {
    if (e.code === 'PIN_MISMATCH') throw e;
    if (allowHttp && !pin) return tryHttp();
    throw e;
  });
}

/** Sign in: → {ticket, enter, user, box, fp, scheme}. */
async function login(host, username, password, { pin = '', allowHttp = false, port, httpPort } = {}) {
  const r = await request(host, '/api/v1/desktop/login', { username, password }, { pin, allowHttp, port, httpPort });
  if (r.status === 404) throw new Error('This box is too old for EHS Connect — update it first (System › Updates).');
  if (!r.json) throw new Error(`The box answered HTTP ${r.status}.`);
  if (!r.json.ok) throw new Error(r.json.error || `Sign-in refused (HTTP ${r.status}).`);
  return { ...r.json, fp: r.fp, scheme: r.scheme };
}

module.exports = { request, login, fpOf, PinError };
