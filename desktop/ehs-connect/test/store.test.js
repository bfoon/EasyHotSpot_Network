'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { Store } = require('../src/store');

const dir = () => fs.mkdtempSync(path.join(os.tmpdir(), 'ehs-store-'));

test('open boxes are still open after a restart, until they are shut', () => {
  const d = dir(), a = new Store(d), x = a.put({ host: '10.0.0.2', aid: 'EHS-1', name: 'Shop', open: true }), y = a.put({ host: '10.0.0.3', aid: 'EHS-2', name: 'Bar', open: true });
  assert.deepEqual(new Store(d).open().map((b) => b.name), ['Shop', 'Bar']);              // in the order they were opened
  a.put({ id: x.id, open: false });
  assert.deepEqual(new Store(d).open().map((b) => b.id), [y.id]);
  assert.equal(new Store(d).box(x.id).name, 'Shop');                                      // still known
});

test('a box keeps its place when its address or its number changes', () => {
  const s = new Store(dir()), x = s.put({ host: '10.0.0.2', aid: '', name: 'New' });
  assert.equal(s.put({ host: '10.0.0.2', aid: 'EHS-1' }).id, x.id);                       // it got its number later
  assert.equal(s.put({ host: '10.0.0.77', aid: 'EHS-1' }).id, x.id);                      // a new lease
  assert.notEqual(s.put({ host: '10.0.0.77', aid: 'EHS-9' }).id, x.id);                   // another box on an address we know
});

test('what version 1 kept is read, and its passwords are gone', () => {
  const d = dir();
  fs.writeFileSync(path.join(d, 'ehs-connect.json'), JSON.stringify({ boxes: { 'EHS-1': { key: 'EHS-1', aid: 'EHS-1', host: '10.0.0.2', name: 'Shop', username: 'admin', secret: 'c2VjcmV0' } }, pins: { 'EHS-1': 'a'.repeat(64) } }));
  const s = new Store(d);
  assert.equal(s.box('EHS-1').id, 'EHS-1');
  assert.equal(s.pin('EHS-1'), 'a'.repeat(64));
  assert.doesNotMatch(fs.readFileSync(s.file, 'utf8'), /secret|username/);
  s.remove('EHS-1');
  assert.equal(s.pin('EHS-1'), '');
});

test('Easy looks the same here and in the box', (t) => {
  const box = path.join(__dirname, '..', '..', '..', 'static', 'buddy', 'easy-fur.js');
  if (!fs.existsSync(box)) return t.skip('only in the whole repository');
  assert.equal(fs.readFileSync(path.join(__dirname, '..', 'renderer', 'easy-fur.js'), 'utf8'), fs.readFileSync(box, 'utf8'), 'copy static/buddy/easy-fur.js to desktop/ehs-connect/renderer/');
});
