'use strict';
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), os = require('os'), path = require('path');
const term = require('../src/term');
const dir = (files) => { const d = fs.mkdtempSync(path.join(os.tmpdir(), 'ehs-term-')); for (const [p, t] of Object.entries(files)) { fs.mkdirSync(path.dirname(path.join(d, p)), { recursive: true }); fs.writeFileSync(path.join(d, p), t); } return d; };

test('the buttons are what the project offers, and no odd name gets into a line', () => {
  const r = term.runs(dir({ 'package.json': JSON.stringify({ scripts: { dev: 'vite', 'x; rm -rf ~': 'boom', '$(id)': 'x', test: 'node --test' } }) }), false).map((x) => x.line);
  assert.ok(r.includes('npm install') && r.includes('npm run dev')); assert.ok(!r.some((l) => /rm -rf|\$\(/.test(l)));
  assert.ok(term.runs(dir({ 'manage.py': '' }), true).some((x) => x.line === 'py manage.py runserver')); assert.deepEqual(term.runs(dir({ 'package.json': '{broken' }), false).map((x) => x.label), ['Install packages']); assert.deepEqual(term.runs(dir({}), false), []);
  assert.ok(term.runs(dir({ 'index.html': '' }), false)[0].line.endsWith('--bind 127.0.0.1'), 'only for this computer');
});
test('a terminal starts in the folder, answers, and ends', { skip: !term.ready() && 'no terminals here', timeout: 30000 }, async () => {
  const d = dir({ 'here.txt': 'x' }); process.env.EHS_CODE_DATA = 'secret-place'; let out = ''; const ended = new Promise((done) => { const t = term.open(d, { cols: 90, rows: 20 }, (k, x) => { if (k === 'data') out += x.d; else done(); }); setTimeout(() => term.write({ id: t.id, d: 'echo a$((40+2))b; ls; env; exit\r' }), 1500); });
  if (process.platform === 'win32') { term.end(); return; } await ended; assert.match(out, /a42b/); assert.match(out, /here\.txt/); assert.ok(!out.includes('secret-place'), 'nothing of the program itself in it');
});
