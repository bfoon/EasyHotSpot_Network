// The codec of EHS Chat's calls: what goes in comes out again, and a broken piece does no harm.
global.window = {}; const V = require('../../static/pocket/voice.js'); let bad = 0; const ok = (n, c, x = '') => { console.log(c ? 'ok  ' : 'BAD ', n, x); if (!c) bad++; };
const N = 3840, sine = (f, a) => Int16Array.from({ length: N }, (_, i) => a * Math.sin(i * 2 * Math.PI * f / 16000)), snr = (p) => { const o = V.open(V.pack(p)); let e = 0, s = 0; for (let i = 0; i < N; i++) { e += (o[i] * 32768 - p[i]) ** 2; s += p[i] ** 2; } return 10 * Math.log10(s / e); };
ok('size', V.pack(sine(440, 8000)).length === 1924); for (const [f, a] of [[200, 9000], [440, 8000], [1200, 12000], [3000, 6000], [440, 300]]) ok(`${f} Hz`, snr(sine(f, a)) > 14, snr(sine(f, a)).toFixed(1) + ' dB');
ok('loudest', V.open(V.pack(Int16Array.from({ length: N }, (_, i) => (i % 40 < 20 ? 32767 : -32768)))).every((x) => x >= -1 && x <= 1)); ok('silence', V.open(V.pack(new Int16Array(N))).every((x) => Math.abs(x) < .001)); ok('broken', V.open(Uint8Array.from({ length: 600 }, () => Math.random() * 256)).every((x) => x >= -1 && x <= 1));
process.exit(bad ? 1 : 0);
