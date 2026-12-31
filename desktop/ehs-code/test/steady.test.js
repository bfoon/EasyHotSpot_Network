'use strict';
const test = require('node:test'), assert = require('node:assert'), { Steady, isHard } = require('../src/steady');
const mk = () => { const x = { t: 1e6, net: 'home' }; x.s = new Steady({ now: () => x.t, nets: () => x.net }); x.ask = (seen, hard, dt = 9000) => { x.t += dt; return x.s.next(seen, hard); }; x.ask('near'); return x; };
test('a busy box that answers every second or third question is there all the time', () => { const x = mk(); for (let i = 0; i < 200; i++) assert.equal(x.ask(i % 3 ? 'off' : 'near', false, 6000), 'near'); assert.equal(x.s.moves.length, 0); });
test('pages keep coming: a question that got lost means nothing', () => { const x = mk(); for (let i = 0; i < 50; i++) { x.t += 1000; x.s.proof(); assert.equal(x.ask('off'), 'near'); } });
test('silence for good: given up after some tries. Refused: sooner. Left the house: at once', () => {
  const n = (hard, go) => { const x = mk(); if (go) x.net = 'cafe'; let k = 1; while (x.ask(go ? 'away' : 'off', hard, 3000) === 'near') k++; return [k, x.s.link]; }; const a = n(false), b = n(true), c = n(false, true); assert.ok(a[0] >= 5 && a[0] <= 9, `${a}`); assert.deepEqual(b, [3, 'off']); assert.deepEqual(c, [2, 'away']);
});
test('back again: at once after a long time, and only with proof when it comes and goes', () => {
  const x = mk(); while (x.s.link === 'near') x.ask('off', true, 3000); x.t += 60000; assert.equal(x.ask('near'), 'near');
  for (let i = 0; i < 3; i++) { while (x.s.link === 'near') x.ask('off', true, 3000); while (x.s.link === 'off') x.ask('near', false, 3000); } while (x.s.link === 'near') x.ask('off', true, 3000); let k = 1; while (x.ask('near', false, 3000) === 'off') k++; assert.ok(k >= 4);
});
test('away works: home is taken only when it stays', () => { const x = mk(); x.net = 'cafe'; x.ask('away'); x.ask('away'); assert.equal(x.s.link, 'away'); assert.equal(x.ask('near'), 'away'); assert.equal(x.ask('away'), 'away'); assert.equal(x.ask('near'), 'away'); assert.equal(x.ask('near'), 'away'); assert.equal(x.ask('near'), 'near'); });
test('refused is not silence', () => { assert.ok(isHard({ code: 'ECONNREFUSED' })); assert.ok(isHard({ cause: { code: 'ENETUNREACH' } })); assert.ok(!isHard(new Error('The box did not answer in time.'))); });
