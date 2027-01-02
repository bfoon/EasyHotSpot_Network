'use strict';
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), path = require('path');
const { decide, what } = require('../src/route');
const B = ['https://192.168.1.5', 'https://shop.example.org'], A = 'fb58bc0d-44ab-4125-aec3-08651a7813bb', C = 'ab58bc0d-44ab-4125-aec3-08651a7813bb', at = (f, t, p) => decide(B[0] + f, t.startsWith('/') ? B[0] + t : t, B, p);

test('every app and every file has a tab of its own', () => {
  assert.equal(at('/files/apps/', '/files/apps/docs/').to, 'tab'); assert.equal(at('/files/apps/docs/', `/files/office/doc/${A}/`).to, 'tab'); assert.equal(at('/files/', `/files/apps/view/${A}/`, true).app, 'file');
  assert.equal(what(`/files/apps/view/${A}/`).key, what(`/files/office/doc/${A}/`).key); assert.equal(what(`/files/office/sheet/local-${A}/`).key, `file:local-${A}`);
  assert.equal(at(`/files/office/doc/${A}/`, `/files/office/doc/${C}/`).to, 'tab');
});
test('inside an app its pages stay in the tab', () => {
  assert.equal(at('/files/', `/files/f/${A}/`).to, 'here'); assert.equal(at('/files/shop/', '/files/shop/stock/').to, 'here'); assert.equal(at('/files/shop/', '/files/shop/till/').to, 'tab');
  assert.equal(at('/files/apps/docs/', '/files/office/api/new/').to, 'here');            // a form that makes a file: its answer leads to the new tab
  assert.equal(at('/login/?next=/files/apps/', '/files/apps/docs/').to, 'here'); assert.equal(at('/files/sign/new/?file=1', `/files/sign/${A}/`).to, 'here'); assert.equal(at('/files/sign/', `/files/sign/${A}/`).to, 'tab');
});
test('Meeting Notes: the list in one tab, each meeting in its own', () => {
  assert.equal(at('/files/apps/', '/files/meetings/').key, 'app:/files/meetings/'); assert.equal(at('/files/meetings/', '/files/meetings/').to, 'here');
  const a = at('/files/meetings/', `/files/meetings/${A}/#mic`); assert.equal(a.to, 'tab'); assert.equal(a.key, `meeting:${A}`); assert.equal(a.app, 'meetings'); assert.equal(a.path, `/files/meetings/${A}/#mic`);
  assert.equal(at(`/files/meetings/${A}/`, '/files/meetings/').key, 'app:/files/meetings/'); assert.equal(at(`/files/meetings/${A}/`, `/files/meetings/${C}/`).to, 'tab');
  assert.equal(at('/files/meetings/', `/files/planner/${A}/`, true).to, 'tab'); assert.equal(at(`/files/meetings/${A}/`, `/api/v1/pocket/meet/m/${A}/paper.pdf`).to, 'here');
});
test('home is always the first tab; both addresses of the box are the box', () => { assert.equal(at('/files/pdf/', '/files/office/').to, 'home'); assert.equal(at('/files/pdf/', '/').to, 'home'); assert.equal(at('/files/apps/', B[1] + '/files/pdf/').to, 'tab'); });
test('what is not office work leaves the app', () => {
  assert.equal(at('/files/', '/system/').to, 'out'); assert.equal(at('/files/', 'https://example.com/').to, 'out'); assert.equal(at('/files/', 'mailto:a@b.c').to, 'out'); assert.equal(at('/files/', 'https://192.168.1.5.evil.com/files/').to, 'out');
  for (const u of ['javascript:alert(1)', 'file:///etc/passwd', 'ms-settings:x', 'smb://x/y']) assert.equal(at('/files/', u).to, 'no', u);
});
test('what it shares with EHS Connect is the same', () => { for (const f of ['discovery.js', 'boxapi.js', 'store.js', 'steady.js']) { const c = path.join(__dirname, '..', '..', 'ehs-connect', 'src', f); if (fs.existsSync(c)) assert.equal(fs.readFileSync(path.join(__dirname, '..', 'src', f), 'utf8'), fs.readFileSync(c, 'utf8'), f); } });
