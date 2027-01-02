// Which address belongs in which tab. Pure: no Electron here, so it is tested by itself (test/route.test.js).
'use strict';
const ID = '((?:local-)?[0-9a-f]{8}-[0-9a-f-]{27})';
const ITEMS = [                                                    // one file, plan, form…: a tab of its own
  [new RegExp(`^/files/office/(doc|sheet|slides|design)/${ID}/`), (m) => `file:${m[2]}`, (m) => ({ doc: 'docs', sheet: 'sheets', slides: 'slides', design: 'studio' }[m[1]])],
  [new RegExp(`^/files/office/open/${ID}/`), (m) => `file:${m[1]}`, () => 'file'],
  [new RegExp(`^/files/apps/view/${ID}/`), (m) => `file:${m[1]}`, () => 'file'],
  [new RegExp(`^/files/planner/${ID}/`), (m) => `plan:${m[1]}`, () => 'planner'],
  [new RegExp(`^/files/meetings/${ID}/`), (m) => `meeting:${m[1]}`, () => 'meetings'],
  [new RegExp(`^/files/forms/${ID}/`), (m) => `form:${m[1]}`, () => 'forms'],
  [new RegExp(`^/files/flows/case/${ID}/`), (m) => `case:${m[1]}`, () => 'flows'],
  [new RegExp(`^/files/flows/${ID}/`), (m) => `flow:${m[1]}`, () => 'flows'],
  [new RegExp(`^/files/sign/${ID}/`), (m) => `sign:${m[1]}`, () => 'sign'],
];
const APPS = [                                                     // an app: one tab, whatever it shows inside
  ['/files/apps/docs/', 'docs', 'Docs'], ['/files/apps/sheets/', 'sheets', 'Sheets'], ['/files/apps/slides/', 'slides', 'Slides'], ['/files/pdf/', 'pdf', 'PDF'], ['/files/office/studio/', 'studio', 'Studio'],
  ['/files/chat/', 'chat', 'Chat'], ['/files/planner/', 'planner', 'Planner'], ['/files/meetings/', 'meetings', 'Meeting Notes'], ['/files/forms/', 'forms', 'Forms'], ['/files/flows/', 'flows', 'Workflows'], ['/files/sign/', 'sign', 'EasySign'], ['/files/knock/', 'knock', 'Kura and Hanns'],
  ['/files/shop/till/', 'till', 'Till'], ['/files/shop/', 'shop', 'Shop'], ['/files/business/me/', 'payslips', 'My payslips'], ['/files/business/', 'business', 'Business'], ['/files/vouchers/', 'vouchers', 'Vouchers'],
  ['/files/qr/', 'qr', 'QR codes'], ['/files/tools/', 'tools', 'File tools'], ['/files/insights/', 'storage', 'Storage'], ['/insight/', 'storage', 'Insight'], ['/help/', 'file', 'Help'], ['/account/', 'home', 'Account'],
];
const HOME = /^\/($|files\/apps\/($|\?)|files\/office\/($|\?))/;
const MAY = /^\/(login|logout|account|help|files|f|fv|insight|static|media|api|welcome|desktop|outside|office|show|_ehs)(\/|$)/;
const LOAD = /^\/(api\/v1\/files\/(files|folders|archives?)\/[^/]+\/(content|download|zip|preview|thumb|text)|files\/.*\/(export|download|pdf|poster\.pdf|print)(\/|$)|media\/)/;

/** What an address is: {key, app, name} — two addresses with the same key live in the same tab. */
function what(path) {
  if (HOME.test(path)) return { key: 'home', app: 'home', name: 'Home' };
  for (const [rx, key, app] of ITEMS) { const m = rx.exec(path); if (m) return { key: key(m), app: app(m), name: '', item: true }; }
  for (const [root, app, name] of APPS) if (path.startsWith(root)) return { key: `app:${root}`, app, name };
  if (/^\/(login|logout|outside)\//.test(path)) return { key: 'login', app: 'home', name: 'Sign in' };
  if (path.startsWith('/files/')) return { key: 'app:/files/', app: 'files', name: 'Files' };
  return { key: `page:${path.replace(/[?#].*/, '')}`, app: 'file', name: '' };
}

/** A page wants to go somewhere: {to: 'here' | 'tab' | 'out' | 'home' | 'load'}. from, to: whole addresses. bases: the addresses of this box. */
function decide(from, to, bases, popup = false) {
  let u, f; try { u = new URL(to); } catch { return { to: 'no' }; }
  if (u.protocol === 'blob:' || u.protocol === 'data:' || u.href === 'about:blank') return { to: popup ? 'window' : 'here' };
  if (/^(mailto|tel):$/.test(u.protocol)) return { to: 'out' };
  if (!/^https?:$/.test(u.protocol)) return { to: 'no' };
  if (!bases.includes(u.origin)) return { to: 'out' };
  const path = u.pathname + u.search;
  if (LOAD.test(path)) return { to: popup ? 'load' : 'here' };
  if (path !== '/' && !MAY.test(u.pathname)) return { to: 'out' };     // the box's own settings are not office work: the browser has them
  if (!popup && /\/api\//.test(u.pathname)) return { to: 'here' };     // a form that makes something: where it leads is asked again
  const b = what(path); if (b.key === 'home') return { to: 'home', ...b };
  try { f = new URL(from); } catch { f = null; }
  const a = f && bases.includes(f.origin) ? what(f.pathname + f.search) : { key: '' };
  if (a.key === b.key && !popup) return { to: 'here', ...b };
  if (!popup && (a.key === 'login' || b.key === 'login' || (a.key === 'app:/files/sign/' && /^\/files\/sign\/new\//.test(f.pathname)))) return { to: 'here', ...b };
  return { to: 'tab', path: path + u.hash, ...b };
}

module.exports = { what, decide, APPS };
