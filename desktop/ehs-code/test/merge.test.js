'use strict';
const test = require('node:test'), assert = require('node:assert'), { merge, same } = require('../src/merge');
const T = (...l) => l.join('\n') + '\n';
test('both changes stay when they touch other lines', () => {
  assert.equal(merge(T('a', 'b', 'c', 'd', 'e'), T('A', 'b', 'c', 'd', 'e'), T('a', 'b', 'c', 'd', 'E')), T('A', 'b', 'c', 'd', 'E'));
  assert.equal(merge(T('a', 'b', 'c'), T('a', 'x', 'b', 'c'), T('a', 'b')), T('a', 'x', 'b')); assert.equal(merge(T('a'), T('a', 'b'), T('a', 'b')), T('a', 'b')); assert.equal(merge('', 'x', ''), 'x');
});
test('the same lines: nobody decides here', () => { assert.equal(merge(T('a', 'b', 'c'), T('a', 'X', 'c'), T('a', 'Y', 'c')), null); assert.equal(merge('', 'x\n', 'y\n'), null); assert.equal(merge(T('a', 'b'), T('a', 'b', 'x'), T('a', 'b', 'y')), null); });
test('a last line without its end is a line of its own', () => assert.equal(merge('a\nc\nb', 'a\nc\nb\n', 'x\nc\nb'), 'x\nc\nb\n'));
test('by chance: what stands far apart is all there, and the walk finds a longest row', () => {
  let r = 7; const rnd = (n) => (r = (r * 48271) % 2147483647) % n;
  for (let i = 0; i < 400; i++) {
    const o = Array.from({ length: 30 }, (_, k) => (rnd(3) ? `l${k}` : 'same')), a = [...o], b = [...o], at = rnd(12); a.splice(at, rnd(3), ...Array.from({ length: rnd(3) + 1 }, (_, k) => `mine${i}.${k}`)); b.splice(18 + rnd(10), rnd(2), `theirs${i}`);
    const m = merge(T(...o), T(...a), T(...b)); assert.ok(m, `round ${i}`); assert.ok(m.includes(`mine${i}.0`) && m.includes(`theirs${i}`)); assert.equal(merge(T(...o), T(...b), T(...a)), m);
    const x = Array.from({ length: rnd(14) }, () => 'abc'[rnd(3)]), y = Array.from({ length: rnd(14) }, () => 'abc'[rnd(3)]), dp = Array.from({ length: x.length + 1 }, () => Array(y.length + 1).fill(0)); for (let p = x.length - 1; p >= 0; p--) for (let q = y.length - 1; q >= 0; q--) dp[p][q] = x[p] === y[q] ? dp[p + 1][q + 1] + 1 : Math.max(dp[p + 1][q], dp[p][q + 1]);
    const s = same(x, y); assert.equal(s.length, dp[0][0]); s.forEach(([p, q], k) => { assert.equal(x[p], y[q]); if (k) assert.ok(p > s[k - 1][0] && q > s[k - 1][1]); });
  }
});
