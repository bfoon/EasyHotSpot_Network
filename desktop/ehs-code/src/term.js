// Terminals on this computer, in a project's folder. Only this window's own frame may open one and write into it: no page of the box, and
// nothing in a project, has a way to them.
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');

let pty = null, why = ''; const load = () => { if (!pty && !why) try { pty = require('@lydell/node-pty'); } catch (e) { why = e.message; } return pty; };
const all = new Map(); let n = 0;
const shell = () => (process.platform === 'win32' ? [path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe'), ['-NoLogo']] : [[process.env.SHELL, '/bin/bash', '/bin/sh'].find((x) => x && fs.existsSync(x)), ['-l']]);

function open(cwd, { cols = 100, rows = 20 }, on) {
  if (!load()) throw new Error(`Terminals do not work on this computer (${why.split('\n')[0]}).`); if (all.size >= 12) throw new Error('Twelve terminals are open already.');
  const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !/^(ELECTRON|CHROME|EHS_|PORTABLE_EXECUTABLE|APPIMAGE|APPDIR|ORIGINAL_XDG)/.test(k))), [cmd, args] = shell(), id = ++n;
  const p = pty.spawn(cmd, args, { name: 'xterm-256color', cols, rows, cwd, env: { ...env, TERM_PROGRAM: 'EasyCode' } }); all.set(id, p);
  p.onData((d) => on('data', { id, d })); p.onExit(() => { all.delete(id); on('exit', { id }); }); return { id, name: path.basename(cmd).replace(/\.exe$/i, '') };
}
const write = ({ id, d }) => { const p = all.get(id); if (p) p.write(String(d)); }, size = ({ id, cols, rows }) => { const p = all.get(id); if (p && cols > 1 && rows > 1) try { p.resize(Math.min(500, cols | 0), Math.min(200, rows | 0)); } catch { /* just ended */ } };
const close = (id) => { const p = all.get(id); all.delete(id); if (p) try { p.kill(); } catch { /* gone */ } }, end = () => [...all.keys()].forEach(close);

/** What this project offers to run, as buttons. A person presses them: the line is written into the terminal, for everybody to see. */
function runs(dir, win = process.platform === 'win32') {
  const has = (f) => fs.existsSync(path.join(dir, f)), out = [], py = has('.venv') ? (win ? '.venv\\Scripts\\python' : '.venv/bin/python') : win ? 'py' : 'python3', add = (label, line) => out.push({ label, line });
  if (has('package.json')) { let s = {}; try { const j = JSON.parse(fs.readFileSync(path.join(dir, 'package.json'), 'utf8')); s = j.scripts && typeof j.scripts === 'object' ? j.scripts : {}; } catch { /* broken */ } if (!has('node_modules')) add('Install packages', 'npm install'); const names = Object.keys(s).filter((k) => /^[A-Za-z0-9][A-Za-z0-9:_-]{0,40}$/.test(k)); ['dev', 'start', 'test', 'build', ...names].filter((k, i, a) => names.includes(k) && a.indexOf(k) === i).slice(0, 6).forEach((k) => add(k, `npm run ${k}`)); }
  if (has('requirements.txt')) { if (!has('.venv')) add('Python room', win ? 'py -m venv .venv' : 'python3 -m venv .venv'); else add('Install packages', `${py} -m pip install -r requirements.txt`); } if (has('manage.py')) { add('Run Django', `${py} manage.py runserver`); add('Migrate', `${py} manage.py migrate`); }
  for (const f of ['main.py', 'app.py']) if (has(f) && !has('manage.py')) { add(`Run ${f}`, `${py} ${f}`); break; } if (has('go.mod')) add('Run', 'go run .'); if (has('Cargo.toml')) add('Run', 'cargo run'); if (has('composer.json')) add('Install packages', 'composer install'); if (has('index.html') && !has('package.json')) add('Serve the page', `${py} -m http.server 8000 --bind 127.0.0.1`); return out.slice(0, 9);
}

module.exports = { open, write, size, close, end, runs, ready: () => !!load(), home: os.homedir };
