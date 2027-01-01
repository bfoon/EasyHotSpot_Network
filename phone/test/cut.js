// The ears of Meeting Notes cut where somebody breathes, and lose nothing of what was said. node phone/test/cut.js
'use strict';
const assert = require('assert'), { CUT } = require('../../static/pocket/meet-ears.js'), N = 3840;
const piece = (a) => Int16Array.from({ length: N }, (_, i) => Math.sin(i / 6) * a + ((i * 7919) % 13 - 6) * 4);
const run = (plan) => { const c = CUT(), out = []; let t = 0; for (const [a, secs] of plan) for (let i = 0; i < Math.round(secs / .24); i++) { t += .24; const r = c.put(piece(a)); if (r) out.push({ from: t - r.ago, to: t - r.ago + r.secs, loud: r.loud }); } const r = c.end(); if (r) out.push({ from: t - r.ago, to: t - r.ago + r.secs, loud: r.loud }); return out; };
let o = run([[0, 3], [3000, 3], [0, 3], [3000, 2], [0, 3]]); assert.equal(o.length, 2, JSON.stringify(o)); assert(o[0].from <= 3 && o[0].from > 2 && o[0].to >= 6 && o[1].from <= 9 && o[1].to >= 11, JSON.stringify(o));
o = run([[0, 2], [2500, 50]]); assert(o.length >= 4 && o.every((x) => x.to - x.from <= 14.2)); for (let i = 1; i < o.length; i++) assert(Math.abs(o[i].from - o[i - 1].to) < .01, 'nothing between two pieces is lost');
assert.equal(run([[0, 30]]).length, 0, 'silence is not sent'); assert.equal(run([[60, 40]]).length <= 2, true, 'a fan is learned, and then it is silence');
o = run([[40, 6], [400, 3], [40, 3]]); assert.equal(o.length, 1, 'a soft voice in a quiet room is heard');
console.log('cut: ok');
