'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const https = require('node:https');
const { X509Certificate } = require('node:crypto');
const { login, fpOf } = require('../src/boxapi');

test('pinned sign-in checks the peer before any HTTP request', async t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ehs-pin-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  try {
    execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes',
      '-subj', '/CN=localhost', '-keyout', 'key', '-out', 'cert', '-days', '1'], { cwd: dir, stdio: 'ignore' });
  } catch (error) {
    if (error.code === 'ENOENT') return t.skip('openssl required');
    throw error;
  }
  const cert = fs.readFileSync(path.join(dir, 'cert'));
  let requests = 0;
  const server = https.createServer({ cert, key: fs.readFileSync(path.join(dir, 'key')) }, (req, res) => {
    requests++;
    req.resume();
    res.end('{"ok":true}');
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const connect = pin => login('127.0.0.1', 'test', 'fixture', { pin, port: server.address().port });
  await assert.rejects(connect('0'.repeat(64)), { code: 'PIN_MISMATCH' });
  const pin = fpOf(new X509Certificate(cert));
  assert.equal((await connect(pin)).fp, pin);
  assert.equal(requests, 1);
});
