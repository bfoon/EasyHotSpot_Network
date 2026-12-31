'use strict';
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), path = require('path');
const { decide, what } = require('../src/route');
const B = ['https://192.168.1.5', 'https://box-ab12.taptap.example'], at = (f, t, p) => decide(B[0] + f, t.startsWith('/') ? B[0] + t : t, B, p).to;

test('each project has a tab of its own, and home is home', () => {
  assert.equal(at('/ide/', '/ide/shop/'), 'tab'); assert.equal(at('/ide/shop/', '/ide/shop/?file=a.py'), 'here'); assert.equal(at('/ide/shop/', '/ide/ferry/'), 'tab'); assert.equal(at('/ide/shop/', '/ide/'), 'home');
  assert.equal(what('/ide/shop/?a=1').key, what('/ide/shop/').key); assert.equal(at('/ide/shop/', '/forge/r/shop/#tab=commits'), 'tab'); assert.equal(at('/ide/shop/', B[1] + '/ide/ferry/'), 'tab'); assert.equal(at('/login/?next=/ide/', '/ide/shop/'), 'here');
});
test('a page in the making stays in its frame, and a running one keeps a window of this program', () => { assert.equal(at('/ide/shop/', '/ide/site/abcdefghijkl~x/'), 'here'); assert.equal(at('/ide/shop/', '/ide/site/abcdefghijkl~x/', true), 'window'); assert.equal(at('/ide/shop/', 'https://192.168.1.5:8203/', true), 'window'); });
test('what does not belong to coding leaves the program, and what is no web address goes nowhere', () => {
  assert.equal(at('/ide/shop/', '/files/'), 'out'); assert.equal(at('/ide/shop/', 'https://example.com/'), 'out'); assert.equal(at('/ide/shop/', 'https://192.168.1.5.evil.example/ide/shop/'), 'out'); assert.equal(at('/ide/shop/', 'https://192.168.1.5:9999/'), 'out');
  for (const u of ['javascript:alert(1)', 'file:///etc/passwd', 'ms-settings:x', 'smb://x/y', 'vscode://x']) assert.equal(at('/ide/shop/', u), 'no', u);
});
test('what it shares with EHS Connect is the same', () => { for (const f of ['discovery.js', 'boxapi.js', 'store.js', 'steady.js']) { const c = path.join(__dirname, '..', '..', 'ehs-connect', 'src', f); if (fs.existsSync(c)) assert.equal(fs.readFileSync(path.join(__dirname, '..', 'src', f), 'utf8'), fs.readFileSync(c, 'utf8'), f); } });
