"""System › Terminal: `ehs` in the browser — a real terminal on the box (xterm.js on the page, `ehs shell` in a
pseudo-terminal), for admins only.  Sessions live in DATA_DIR/term/<id>/ (see webterm_host); any web worker can
serve any session, because everything goes through those files."""
import base64
import json
import os
import secrets
import shutil
import subprocess
import sys
import time

from django.conf import settings

MAX_PER_USER = 4
KEEP_DONE = 6 * 3600


def root():
    d = settings.DATA_DIR / "term"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _dir(sid):
    if not sid or not all(c.isalnum() or c in "-_" for c in sid):
        raise LookupError("no such session")
    d = root() / sid
    if not (d / "meta.json").exists():
        raise LookupError("no such session")
    return d


def _meta(d):
    return json.loads((d / "meta.json").read_text())


def _alive(d):
    if (d / "exit").exists():
        return False
    try:
        pid = int((d / "pid").read_text())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return (time.time() - (d / "meta.json").stat().st_mtime) < 10      # still starting


def own(sid, user):
    d = _dir(sid)
    if _meta(d).get("uid") != user.pk:
        raise LookupError("no such session")
    return d


def sessions(user):
    out = []
    for d in sorted(root().glob("*/meta.json")):
        d = d.parent
        try:
            m = _meta(d)
        except (OSError, ValueError):
            continue
        if m.get("uid") == user.pk:
            out.append({"sid": d.name, "started": m.get("started"), "alive": _alive(d), "title": m.get("title", "")})
    return out


def cleanup():
    for d in root().iterdir():
        if not d.is_dir():
            continue
        with __import__("contextlib").suppress(OSError):
            done = (d / "exit").exists()
            age = time.time() - (d / "meta.json").stat().st_mtime
            if (done and age > KEEP_DONE) or age > 7 * 86400:
                shutil.rmtree(d, ignore_errors=True)


def start(user, cols=100, rows=30, cmd=None, title="", keep=0, group="", limit=MAX_PER_USER):
    """cmd: what runs in the terminal (default `ehs shell`; MikroTik › Terminal runs the router's own console).
    title: shown on the tab, and lets a page find its own sessions again (mikrotik:<id>).
    keep: seconds it stays without a reader or a keystroke (a project's server runs on while the page is closed).
    group: titles that start with it are counted apart from the others."""
    cleanup()
    live = [s for s in sessions(user) if s["alive"] and s["title"].startswith(group) and (group or not s["title"].startswith("proj:"))]
    if len(live) >= limit:
        raise ValueError(f"You have {len(live)} terminals open — close one first.")
    sid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(4)
    d = root() / sid
    d.mkdir(mode=0o700)
    (d / "meta.json").write_text(json.dumps({"uid": user.pk, "user": user.get_username(), "started": time.time(),
                                             "cols": int(cols), "rows": int(rows), "cmd": cmd, "title": title, "keep": int(keep)}))
    os.mkfifo(d / "in", 0o600)
    os.mkfifo(d / "ctl", 0o600)
    (d / "out").touch()
    (d / "seen").touch()
    subprocess.Popen([sys.executable, "-m", "apps.core.webterm_host", str(d), user.get_username()],
                     cwd=str(settings.BASE_DIR), start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=open(d / "host.log", "ab"), close_fds=True)
    return sid


def read(d, offset, wait=1.0):
    """New output from `offset` (waits up to `wait` seconds for some) → (bytes, new offset, finished)."""
    os.utime(d / "seen")
    end = time.monotonic() + wait
    path = d / "out"
    while True:
        size = path.stat().st_size
        if size < offset:                                   # it grew too long and started again (webterm_host)
            offset = 0
        if size > offset:
            with open(path, "rb") as f:
                f.seek(offset)
                data = f.read(256 * 1024)
            return data, offset + len(data), False
        if (d / "exit").exists():
            return b"", offset, True
        if time.monotonic() >= end:
            return b"", offset, False
        time.sleep(0.05)


def _fifo(d, name, data):
    try:
        fd = os.open(d / name, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        raise LookupError("the session has ended") from None
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def write(d, text):
    _fifo(d, "in", text.encode("utf-8"))


def resize(d, cols, rows):
    _fifo(d, "ctl", (json.dumps({"cols": int(cols), "rows": int(rows)}) + "\n").encode())


def stop(d):
    with __import__("contextlib").suppress(LookupError):
        _fifo(d, "ctl", b'{"stop": 1}\n')


def transcript(d):
    import re
    raw = (d / "out").read_bytes().decode("utf-8", "replace")
    raw = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x01|\x02", "", raw)
    return raw.replace("\r\n", "\n").replace("\r", "")


def encode(data):
    return base64.b64encode(data).decode()


def reference():
    """The command tree for the page's side panel (same one Tab completion uses)."""
    from apps.core.ehs_shell import tree
    from apps.core.management.commands.ehs import Command
    t = tree(Command())
    return [{"name": k, "help": v["help"], "subs": [{"name": n, "help": s["help"]} for n, s in sorted(v["subs"].items())]}
            for k, v in sorted(t.items())]
