'use strict';
const test = require('node:test');
const assert = require('node:assert');
const http = require('http');
const dgram = require('dgram');
const os = require('os');
const fs = require('fs');
const path = require('path');
const { expandRange, parseIdentity, hello, Discovery } = require('../src/discovery');
const { Store } = require('../src/store');
const { fpOf } = require('../src/boxapi');

test('ranges', () => {
  assert.deepStrictEqual(expandRange('10.10.10.0/29'), ['10.10.10.1', '10.10.10.2', '10.10.10.3', '10.10.10.4', '10.10.10.5', '10.10.10.6']);
  assert.deepStrictEqual(expandRange('192.168.1.2-192.168.1.4'), ['192.168.1.2', '192.168.1.3', '192.168.1.4']);
  assert.deepStrictEqual(expandRange('10.10.10.2'), ['10.10.10.2']);
  assert.throws(() => expandRange('10.0.0.0/8'));
  assert.throws(() => expandRange('box.local'));
  assert.strictEqual(expandRange('10.0.0.0/16').length, 1024);       // capped
});

test('identity parsing keeps only what a box says', () => {
  const r = parseIdentity({ app: 'easyhotspot', name: 'TapTap box', aid: 'EHS-AB12', version: '1.0.0', uptime: 90,
                            fp: 'a'.repeat(64), https: true, addrs: [{ iface: 'enp0s31f6', ip: '10.10.10.2', mac: '48:4d:7e:d8:ef:2b' }] }, '10.10.10.2');
  assert.strictEqual(r.key, 'EHS-AB12');
  assert.strictEqual(r.mac, '48:4d:7e:d8:ef:2b');
  assert.strictEqual(parseIdentity({ app: 'other' }, '1.2.3.4'), null);
  assert.strictEqual(parseIdentity({ app: 'easyhotspot', fp: 'zz' }, '1.2.3.4').fp, '');
});

test('hello over http and a sweep find a box', async () => {
  const srv = http.createServer((req, res) => {
    if (req.url === '/api/v1/desktop/hello') res.end(JSON.stringify({ app: 'easyhotspot', name: 'Lab box', aid: 'EHS-LAB' }));
    else { res.statusCode = 404; res.end(); }
  });
  await new Promise((r) => srv.listen(80, '127.0.0.1', r)).catch(() => {});
  if (!srv.listening) return;                     // port 80 not allowed here
  const rec = await hello('127.0.0.1');
  assert.strictEqual(rec.name, 'Lab box');
  const d = new Discovery();
  const found = await d.sweep('127.0.0.1-127.0.0.2', { timeout: 500 });
  assert.strictEqual(found.length, 1);
  assert.strictEqual(d.list()[0].aid, 'EHS-LAB');
  srv.close();
});

test('udp: a box that announces itself is listed', async () => {
  const d = new Discovery();
  const got = new Promise((resolve) => d.on('box', resolve));
  d.start();
  await new Promise((r) => setTimeout(r, 200));
  const s = dgram.createSocket('udp4');
  s.send(JSON.stringify({ ehs: 'here', app: 'easyhotspot', name: 'Announcer', aid: 'EHS-UDP' }), 5680, '127.0.0.1');
  const b = await Promise.race([got, new Promise((r) => setTimeout(() => r(null), 2000))]);
  s.close(); d.stop();
  assert.ok(b, 'announcement received');
  assert.strictEqual(b.name, 'Announcer');
});

test('store keeps passwords only encrypted', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ehsc-'));
  const crypt = { available: () => true, encrypt: (s) => Buffer.from('x' + s).toString('base64'),
                  decrypt: (b) => Buffer.from(b, 'base64').toString().slice(1) };
  const st = new Store(dir, crypt);
  const pub = st.upsert({ host: '10.10.10.2', aid: 'EHS-1', name: 'Box', password: 'Secr3t!' });
  assert.strictEqual(pub.remembered, true);
  assert.ok(!fs.readFileSync(st.file, 'utf8').includes('Secr3t!'));
  assert.strictEqual(new Store(dir, crypt).password('EHS-1'), 'Secr3t!');
  st.setPin('10.10.10.2', 'f'.repeat(64));
  assert.strictEqual(new Store(dir, crypt).pin('10.10.10.2'), 'f'.repeat(64));
  st.upsert({ host: '10.10.10.2', aid: 'EHS-1', password: '' });
  assert.strictEqual(new Store(dir, crypt).password('EHS-1'), '');
});

test('certificate fingerprints match from DER and PEM', () => {
  const der = Buffer.from('hello certificate');
  const pem = `-----BEGIN CERTIFICATE-----\n${der.toString('base64')}\n-----END CERTIFICATE-----\n`;
  assert.strictEqual(fpOf({ raw: der }), fpOf({ data: pem }));
});
