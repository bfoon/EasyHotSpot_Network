// Two people changed the same text: line by line, both changes stay. Only where they touch the same lines nobody can decide it here.
'use strict';

/** Which lines of a stand in b: [[i, j], …], growing. Myers' walk; null when the texts have too little in common. */
function same(a, b, most = 6000) {
  let s = 0, ea = a.length, eb = b.length; const head = [], tail = [];
  while (s < ea && s < eb && a[s] === b[s]) { head.push([s, s]); s++; }
  while (ea > s && eb > s && a[ea - 1] === b[eb - 1]) tail.push([--ea, --eb]);
  const n = ea - s, m = eb - s, max = n + m, mid = [];
  if (n && m) {
    if (max > most) return null;
    const v = new Int32Array(2 * max + 2), steps = []; let end = -1;
    walk: for (let d = 0; d <= max; d++) {
      steps.push(v.slice(max - d, max + d + 1));                    // only what this step can have touched
      for (let k = -d; k <= d; k += 2) {
        let x = k === -d || (k !== d && v[max + k - 1] < v[max + k + 1]) ? v[max + k + 1] : v[max + k - 1] + 1, y = x - k;
        while (x < n && y < m && a[s + x] === b[s + y]) { x++; y++; }
        v[max + k] = x; if (x >= n && y >= m) { end = d; break walk; }
      }
    }
    let x = n, y = m;
    for (let d = end; d > 0; d--) {
      const o = steps[d], at = (k) => (Math.abs(k) > d ? -1 : o[k + d]), k = x - y, pk = k === -d || (k !== d && at(k - 1) < at(k + 1)) ? k + 1 : k - 1, px = at(pk), py = px - pk;
      while (x > px && y > py) mid.push([s + --x, s + --y]);
      x = px; y = py;
    }
    while (x > 0 && y > 0) mid.push([s + --x, s + --y]);
  }
  return head.concat(mid.reverse(), tail.reverse());
}

/** base, and what each made of it → the text with both changes, or null when they touch the same place. */
function merge(base, mine, theirs) {
  if (mine === theirs || theirs === base) return mine; if (mine === base) return theirs;
  const cut = (t) => t.split(/(?<=\n)/), o = cut(base), a = cut(mine), b = cut(theirs), sa = same(o, a), sb = same(o, b); if (!sa || !sb) return null;
  const ma = new Map(sa), mb = new Map(sb), out = []; let i = 0, x = 0, y = 0;
  for (;;) {
    let n = i; while (n < o.length && !(ma.has(n) && mb.has(n))) n++;          // the next line all three still have
    const ex = n < o.length ? ma.get(n) : a.length, ey = n < o.length ? mb.get(n) : b.length, O = o.slice(i, n).join(''), A = a.slice(x, ex).join(''), B = b.slice(y, ey).join('');
    if (A === B || B === O) out.push(A); else if (A === O) out.push(B); else return null;
    if (n >= o.length) return out.join('');
    out.push(o[n]); i = n + 1; x = ex + 1; y = ey + 1;
  }
}

module.exports = { merge, same };
