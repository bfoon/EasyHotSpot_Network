'use strict';
const test = require('node:test');
const assert = require('node:assert');
const https = require('https');
const crypto = require('crypto');
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { meet, PinError } = require('../src/boxapi');

function cert() {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'ehsc-tls-'));
  execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=box',
    '-keyout', path.join(d, 'k.pem'), '-out', path.join(d, 'c.pem')], { stdio: 'ignore' });
  const pem = fs.readFileSync(path.join(d, 'c.pem'), 'utf8');
  const der = Buffer.from(pem.replace(/-----[^-]+-----/g, '').replace(/\s+/g, ''), 'base64');
  return { key: fs.readFileSync(path.join(d, 'k.pem')), cert: pem, fp: crypto.createHash('sha256').update(der).digest('hex') };
}

test('meeting a box over https with the certificate pinned', async () => {
  const c = cert();
  let who = { app: 'easyhotspot', aid: 'EHS-1', name: 'Shop' };
  const srv = https.createServer({ key: c.key, cert: c.cert }, (_req, res) => { res.setHeader('Content-Type', 'application/json'); res.end(JSON.stringify(who)); });
  await new Promise((r) => srv.listen(0, '127.0.0.1', r));
  const port = srv.address().port;
  const r = await meet('127.0.0.1', { pin: c.fp, port });
  assert.deepStrictEqual([r.who.aid, r.fp, r.scheme], ['EHS-1', c.fp, 'https']);
  assert.strictEqual((await meet('127.0.0.1', { port })).fp, c.fp);                     // the first time: it learns it
  await assert.rejects(meet('127.0.0.1', { pin: 'b'.repeat(64), port }), (e) => e instanceof PinError);
  who = { app: 'printer' };
  await assert.rejects(meet('127.0.0.1', { pin: c.fp, port }), /not an EasyHotSpot box/);
  srv.closeAllConnections(); srv.close();
});
