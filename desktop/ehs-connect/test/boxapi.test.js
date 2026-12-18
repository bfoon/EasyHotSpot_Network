'use strict';
const test = require('node:test');
const assert = require('node:assert');
const https = require('https');
const crypto = require('crypto');
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { login, PinError } = require('../src/boxapi');

function cert() {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'ehsc-tls-'));
  execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=box',
    '-keyout', path.join(d, 'k.pem'), '-out', path.join(d, 'c.pem')], { stdio: 'ignore' });
  const pem = fs.readFileSync(path.join(d, 'c.pem'), 'utf8');
  const der = Buffer.from(pem.replace(/-----[^-]+-----/g, '').replace(/\s+/g, ''), 'base64');
  return { key: fs.readFileSync(path.join(d, 'k.pem')), cert: pem, fp: crypto.createHash('sha256').update(der).digest('hex') };
}

test('sign-in over https with the certificate pinned', async (t) => {
  const c = cert();
  const srv = https.createServer({ key: c.key, cert: c.cert }, (req, res) => {
    let b = '';
    req.on('data', (x) => { b += x; });
    req.on('end', () => {
      const j = JSON.parse(b || '{}');
      res.setHeader('Content-Type', 'application/json');
      if (j.password === 'right') res.end(JSON.stringify({ ok: true, ticket: 't1', enter: '/desktop/enter/t1/', user: { name: 'admin', role: 'superadmin' }, box: { aid: 'EHS-1' } }));
      else { res.statusCode = 401; res.end(JSON.stringify({ ok: false, error: 'Wrong user name or password.' })); }
    });
  });
  await new Promise((r) => srv.listen(0, '127.0.0.1', r));
  const port = srv.address().port;
  const r = await login('127.0.0.1', 'admin', 'right', { pin: c.fp, port, allowHttp: false });
  assert.strictEqual(r.ticket, 't1');
  assert.strictEqual(r.fp, c.fp);
  assert.strictEqual(r.scheme, 'https');
  await assert.rejects(login('127.0.0.1', 'admin', 'wrong', { pin: c.fp, port, allowHttp: false }), /Wrong user name/);
  await assert.rejects(login('127.0.0.1', 'admin', 'right', { pin: 'b'.repeat(64), port }), (e) => e instanceof PinError);
  const first = await login('127.0.0.1', 'admin', 'right', { port, allowHttp: false });      // first use: no pin yet, learns it
  assert.strictEqual(first.fp, c.fp);
  srv.closeAllConnections(); srv.close();
});
