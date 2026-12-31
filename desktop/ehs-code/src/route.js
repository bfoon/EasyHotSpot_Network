// Which address belongs in which tab. Pure: no Electron here (test/route.test.js).
'use strict';
const PROJECT = /^\/ide\/([a-z0-9][a-z0-9._-]{0,59})\//, MAY = /^\/(ide|forge|codesec|docker|help|login|logout|account|outside|static|media|api)(\/|$)/;

/** What an address is: {key, name}. Two addresses with the same key live in the same tab. */
function what(path) {
  const m = PROJECT.exec(path); if (m && m[1] !== 'site') return { key: `code:${m[1]}`, name: m[1], project: m[1] };
  if (/^\/(login|logout|outside)\//.test(path)) return { key: 'login', name: 'Sign in' };
  if (/^\/($|\?|ide\/($|\?))/.test(path)) return { key: 'home', name: 'Projects' };
  const g = /^\/forge\/r\/([^/]+)\//.exec(path); if (g) return { key: `git:${g[1]}`, name: g[1] };
  return { key: `page:${path.replace(/[?#].*/, '')}`, name: '' };
}

/** A page wants to go somewhere: {to: here | tab | out | home | window | no}. bases: the addresses of this box. */
function decide(from, to, bases, popup = false) {
  let u, f; try { u = new URL(to); } catch { return { to: 'no' }; }
  if (u.protocol === 'blob:' || u.protocol === 'data:' || u.href === 'about:blank') return { to: popup ? 'window' : 'here' };
  if (/^(mailto|tel):$/.test(u.protocol)) return { to: 'out' }; if (!/^https?:$/.test(u.protocol)) return { to: 'no' };
  if (!bases.includes(u.origin)) return bases.some((b) => new URL(b).hostname === u.hostname) && +u.port >= 8200 && +u.port <= 8215 ? { to: 'window' } : { to: 'out' };      // a page that runs in the box: only this window has its sign-in
  const path = u.pathname + u.search; if (path !== '/' && !MAY.test(u.pathname)) return { to: 'out' }; if (/^\/ide\/site\//.test(path)) return { to: popup ? 'window' : 'here' };
  const b = what(path); if (b.key === 'home') return { to: 'home', ...b }; try { f = new URL(from); } catch { f = null; }
  const a = f && bases.includes(f.origin) ? what(f.pathname + f.search) : { key: '' };
  if (!popup && (a.key === b.key || a.key === 'login' || b.key === 'login' || a.key.startsWith('page:') || (a.key.startsWith('git:') && b.key.startsWith('page:')))) return { to: 'here', ...b };
  return { to: 'tab', path: path + u.hash, ...b };
}

module.exports = { what, decide };
