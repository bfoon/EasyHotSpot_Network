"""Project terminals (Code & pipelines › a project › Terminal) — the root side.

A workspace is a container per person and project (ehs-ws-<id>), with the code in a volume of its own. Other languages
and databases join its network, so they all share one "localhost". It gets no folder of the box, no Docker socket, few
capabilities, and limits.

* ws_ticket   checks everything and writes a one-time ticket (60 seconds) for /usr/local/sbin/ehs-projshell, which the
              web app runs through sudo in a pseudo-terminal. A ticket opens a project's terminal, never a root shell:
              its folder is not the one ehs-rootshell reads.
* ws_state    what runs, and which ports its programs opened      * ws_stop / ws_remove (remove: its files too)
* ws_doors    nginx in front of the pages being developed: ports 8200–8215, each asked of the box (who, which page)
* ws_files / ws_read / ws_write / ws_move / ws_delete   the project's files, for the web IDE (apps/ide). A program in the
              container is root in there and may put links anywhere: every step of a path is opened without following one,
              so nothing outside the project's folder can be read or written
* ws_exec     one command inside the container (never on the box), with a time limit and a limit on what it prints
"""
import base64
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time
from pathlib import Path

from .docker import APP, CACHE, IMAGE, SVC, _dry, _listening

TICKETS = "/run/ehs-projshell"
RUN = "/run/ehs-ws"
BIN = "/usr/local/sbin"
DOORS = "/etc/nginx/conf.d/ehs-previews.conf"
PORTS = range(8200, 8216)
SERVICES = ("postgres", "redis", "mariadb", "mongo")
ID = re.compile(r"^[a-z0-9]{12}$")
REPO = re.compile(r"^[a-z0-9][a-z0-9._-]{0,59}$")
BRANCH = re.compile(r"^(?!-)(?!.*\.\.)[A-Za-z0-9._/-]{1,100}$")
USER = re.compile(r"^[\w.@+-]{1,150}$")
TTL = 60
GIT_PORT = 7979


def _tool(t):
    if not CACHE.match(str(t.get("key", ""))) or not IMAGE.match(str(t.get("image", ""))) or len(t["image"]) > 255 or \
            (t.get("cache") and not CACHE.match(t["cache"])):
        raise ValueError("bad language")
    return {"key": t["key"], "image": t["image"], "cache": t.get("cache") or "", "name": re.sub(r"[^\w .+/#()-]", "", str(t.get("name") or t["key"]))[:40]}


def cmd_ws_ticket(self, kind, user, plan):
    if not USER.match(str(user or "")):
        raise ValueError("bad user")
    d = {"kind": kind, "user": user, "tab": secrets.token_hex(6)}
    if kind == "live":
        if not APP.match(str(plan.get("app", ""))) or not SVC.match(str(plan.get("part", ""))):
            raise ValueError("bad app")
        d["container"] = f"ehs-{plan['app']}-{plan['part']}"
    elif kind == "project":
        if not ID.match(str(plan.get("id", ""))) or not REPO.match(str(plan.get("repo", ""))) or ".." in plan["repo"] or \
                not BRANCH.match(str(plan.get("branch", ""))):
            raise ValueError("bad project")
        services = list(dict.fromkeys(plan.get("services") or []))
        if any(s not in SERVICES for s in services):
            raise ValueError("bad service")
        token = str(plan.get("token") or "")
        if token and not re.match(r"^[A-Za-z0-9+/=]{8,400}$", token):
            raise ValueError("bad token")
        d.update(id=plan["id"], repo=plan["repo"], branch=plan["branch"], tool=_tool(plan["tool"]), services=services, token=token,
                 email=re.sub(r"[^\w.@+-]", "", str(plan.get("email") or ""))[:120] or f"{re.sub(r'[^A-Za-z0-9.-]', '', user)}@box",
                 memory_mb=max(256, min(int(plan.get("memory_mb") or 2048), 262144)), cpus=max(0.1, min(float(plan.get("cpus") or 2), 64)),
                 as_user=os.environ.get("EHS_WEB_USER", "ehs"))
    else:
        raise ValueError("bad kind")
    if _dry(self):
        return {"ticket": "0" * 32, "dry": True}
    os.makedirs(TICKETS, mode=0o700, exist_ok=True)
    os.chmod(TICKETS, 0o700)
    now = time.time()
    for f in os.listdir(TICKETS):
        try:
            if os.path.getmtime(os.path.join(TICKETS, f)) < now - TTL:
                os.remove(os.path.join(TICKETS, f))
        except OSError:
            pass
    d["exp"] = now + TTL
    t = secrets.token_hex(16)
    fd = os.open(os.path.join(TICKETS, t + ".json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f)
    if not os.path.exists(f"{BIN}/ehs-projshell"):
        from . import shell
        shell.install(self)
    return {"ticket": t}


def _id(i):
    if not ID.match(str(i or "")):
        raise ValueError("bad workspace")
    return i


def cmd_ws_state(self, id, main=False):
    """``main``: also which language the first container speaks (it has no name of its own for that)."""
    _id(id)
    rc, out, _ = self.runner.run(["docker", "ps", "--filter", f"label=ehs.ws={id}", "--format", "{{.Names}}"], timeout=20)
    names = (out or "").split()
    base = f"ehs-ws-{id}"
    r = {"on": base in names, "tools": [], "services": [], "ports": []}
    for n in names:
        rest = n[len(base) + 1:]
        if rest.startswith("t-"):
            r["tools"].append(rest[2:])
        elif rest in SERVICES:
            r["services"].append(rest)
    if r["on"] and main:
        rc, first, _ = self.runner.run(["docker", "exec", base, "cat", "/tmp/.ehs-tool"], timeout=20)
        if rc == 0 and CACHE.match((first or "").strip()):
            r["main"] = first.strip()
    if r["on"]:
        rc, pid, _ = self.runner.run(["docker", "inspect", "--format", "{{.State.Pid}}", base], timeout=20)
        if rc == 0 and (pid or "").strip().isdigit():
            pid = pid.strip()
            seen = _listening(self.runner.read(f"/proc/{pid}/net/tcp")) | _listening(self.runner.read(f"/proc/{pid}/net/tcp6"), True)
            own = {5432: "postgres", 6379: "redis", 3306: "mariadb", 27017: "mongo"}
            r["ports"] = sorted({p for p, _how in seen if p != GIT_PORT and own.get(p) not in r["services"]})[:30]
    return r


def cmd_ws_stop(self, id, remove=False):
    """Its containers end; with remove also its files (the code that was not pushed, installed packages, databases)."""
    _id(id)
    rc, out, _ = self.runner.run(["docker", "ps", "-aq", "--filter", f"label=ehs.ws={id}"], timeout=30)
    ids = [x for x in (out or "").split() if re.match(r"^[a-f0-9]{12,64}$", x)]
    if ids:
        self.runner.run(["docker", "rm", "-f"] + ids, timeout=120)
    self.runner.run(["systemctl", "stop", f"ehs-ws-{id}"], timeout=30)
    if remove:
        for v in [f"ehs-ws-{id}"] + [f"ehs-ws-{id}-{s}" for s in SERVICES]:
            self.runner.run(["docker", "volume", "rm", "-f", v], timeout=120)
    if not _dry(self):
        shutil.rmtree(os.path.join(RUN, id), ignore_errors=True)
    return {"ok": True}


def cmd_ws_service_stop(self, id, service):
    _id(id)
    if service not in SERVICES:
        raise ValueError("bad service")
    self.runner.run(["docker", "rm", "-f", f"ehs-ws-{id}-{service}"], timeout=60)
    return {"ok": True}


# ------------------------------------------------------------------ the project's files, for the web IDE
SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".gradle", ".dart_tool", ".next", ".nuxt", ".cache", ".home"}
MAX_FILES, MAX_READ, MAX_WRITE = 20000, 12_000_000, 6_000_000
_where = {}


def _project(self, id, repo):
    """The project's folder in the workspace's volume, opened. → a folder descriptor"""
    _id(id)
    if not REPO.match(str(repo or "")) or ".." in repo:
        raise ValueError("bad project")
    root = _where.get(id)
    if not root or not os.path.isdir(root):
        rc, out, _ = self.runner.run(["docker", "volume", "inspect", "--format", "{{.Mountpoint}}", f"ehs-ws-{id}"], timeout=20)
        root = (out or "").strip()
        if rc != 0 or not root.startswith("/") or not os.path.isdir(root):
            raise RuntimeError("no workspace yet")
        _where[id] = root
    try:
        return os.open(os.path.join(root, repo), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise RuntimeError("no code yet") from None


def _parts(path):
    p = [x for x in str(path or "").split("/") if x]
    if not p or len(p) > 40 or any(x in (".", "..") or "\0" in x or len(x.encode()) > 250 for x in p) or p[0] == ".git":
        raise ValueError("bad path")
    return p


def _folder(root, parts, make=False):
    """The folder of these steps, below root, without following a link. → a descriptor (the caller closes it)"""
    fd = os.dup(root)
    try:
        for x in parts:
            if make:
                try:
                    os.mkdir(x, 0o755, dir_fd=fd)
                except FileExistsError:
                    pass
            nxt = os.open(x, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except OSError as e:
        os.close(fd)
        raise RuntimeError(f"{'/'.join(parts)}: {e.strerror}") from None


def _get(root, path, limit):
    parts = _parts(path)
    d = _folder(root, parts[:-1])
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=d)
    except OSError as e:
        raise RuntimeError(f"{path}: {e.strerror}") from None
    finally:
        os.close(d)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError(f"{path}: not a file")
        return f.read(limit + 1), st


def cmd_ws_files(self, id, repo):
    """{"files": {path: [changed (ns), size]}, "dirs": [...], "full": were there too many}"""
    if _dry(self):
        return {"files": {}, "dirs": [], "full": False}
    root, files, dirs = _project(self, id, repo), {}, []
    full = False
    todo = [(os.dup(root), "")]
    os.close(root)
    while todo:
        fd, at = todo.pop()
        try:
            with os.scandir(fd) as it:
                for e in it:
                    p = at + e.name
                    try:
                        e.name.encode()
                        st = e.stat(follow_symlinks=False)
                    except (OSError, UnicodeEncodeError):
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        if e.name in SKIP or p.count("/") > 30:
                            continue
                        if len(dirs) < MAX_FILES:
                            dirs.append(p)
                            try:
                                todo.append((os.open(e.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd), p + "/"))
                            except OSError:
                                continue
                    elif stat.S_ISREG(st.st_mode):
                        if len(files) >= MAX_FILES:
                            full = True
                            break
                        files[p] = [st.st_mtime_ns, st.st_size]
        finally:
            os.close(fd)
        if full:
            for f, _p in todo:
                os.close(f)
            break
    return {"files": files, "dirs": sorted(dirs), "full": full}


def cmd_ws_read(self, id, repo, paths, limit=1_500_000):
    """{path: {"data": base64, "at": changed (ns)}} of many files; what is larger or gone is left out."""
    if _dry(self):
        return {}
    root, out, total = _project(self, id, repo), {}, 0
    try:
        for p in list(paths)[:2000]:
            try:
                data, st = _get(root, p, min(int(limit), MAX_READ))
            except (RuntimeError, ValueError):
                continue
            if len(data) > min(int(limit), MAX_READ):
                continue
            total += len(data)
            if total > MAX_READ:
                break
            out[p] = {"data": base64.b64encode(data).decode(), "at": st.st_mtime_ns}
    finally:
        os.close(root)
    return out


def cmd_ws_write(self, id, repo, files):
    """Write {path: base64}; folders are made. A new file takes the old one's place at once: never half a file. → {path: changed (ns)}"""
    if _dry(self):
        return {p: 0 for p in files}
    root, out = _project(self, id, repo), {}
    try:
        for p, b in list(files.items())[:500]:
            parts, data = _parts(p), base64.b64decode(b)
            if len(data) > MAX_WRITE:
                raise ValueError(f"{p} is too large")
            d = _folder(root, parts[:-1], make=True)
            try:
                mode = 0o644
                try:
                    st = os.stat(parts[-1], dir_fd=d, follow_symlinks=False)
                    if stat.S_ISDIR(st.st_mode):
                        raise RuntimeError(f"{p} is a folder")
                    mode = stat.S_IMODE(st.st_mode) & 0o777 if stat.S_ISREG(st.st_mode) else 0o644
                except FileNotFoundError:
                    pass
                tmp = f".ehs-{secrets.token_hex(6)}"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=d)
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(data)
                        os.fchmod(f.fileno(), mode)
                        at = os.fstat(f.fileno())
                    os.replace(tmp, parts[-1], src_dir_fd=d, dst_dir_fd=d)
                except OSError as e:
                    try:
                        os.unlink(tmp, dir_fd=d)
                    except OSError:
                        pass
                    raise RuntimeError(f"{p}: {e.strerror}") from None
                f = os.stat(parts[-1], dir_fd=d, follow_symlinks=False)
                out[p] = f.st_mtime_ns or at.st_mtime_ns
            finally:
                os.close(d)
    finally:
        os.close(root)
    return out


def cmd_ws_mkdir(self, id, repo, path):
    if not _dry(self):
        root = _project(self, id, repo)
        try:
            os.close(_folder(root, _parts(path), make=True))
        finally:
            os.close(root)
    return {"ok": True}


def cmd_ws_move(self, id, repo, src, dst):
    a, b = _parts(src), _parts(dst)
    if _dry(self):
        return {"ok": True}
    if b[:len(a)] == a:
        raise ValueError("a folder cannot go into itself")
    root = _project(self, id, repo)
    try:
        da = _folder(root, a[:-1])
        try:
            db = _folder(root, b[:-1], make=True)
            try:
                try:
                    os.stat(b[-1], dir_fd=db, follow_symlinks=False)
                    raise RuntimeError(f"{dst} exists already")
                except FileNotFoundError:
                    pass
                try:
                    os.rename(a[-1], b[-1], src_dir_fd=da, dst_dir_fd=db)
                except OSError as e:
                    raise RuntimeError(f"{src}: {e.strerror}") from None
            finally:
                os.close(db)
        finally:
            os.close(da)
    finally:
        os.close(root)
    return {"ok": True}


def cmd_ws_delete(self, id, repo, path):
    parts = _parts(path)
    if _dry(self):
        return {"ok": True}
    root = _project(self, id, repo)
    try:
        d = _folder(root, parts[:-1])
        try:
            st = os.stat(parts[-1], dir_fd=d, follow_symlinks=False)
            if stat.S_ISDIR(st.st_mode):
                shutil.rmtree(parts[-1], dir_fd=d)             # (does not follow links: shutil.rmtree.avoids_symlink_attacks)
            else:
                os.unlink(parts[-1], dir_fd=d)
        except OSError as e:
            raise RuntimeError(f"{path}: {e.strerror}") from None
        finally:
            os.close(d)
    finally:
        os.close(root)
    return {"ok": True}


def cmd_ws_exec(self, id, repo, line, tool="", seconds=120, limit=120_000, env=None):
    """One command line in the project's folder, inside the container. → {"rc", "out", "cut", "late"}"""
    _id(id)
    if not REPO.match(str(repo or "")) or ".." in repo or (tool and not CACHE.match(str(tool))):
        raise ValueError("bad project")
    if not isinstance(line, str) or not line.strip() or len(line) > 20000 or "\0" in line:
        raise ValueError("bad command")
    seconds = max(1, min(int(seconds), 900))
    if _dry(self):
        return {"rc": 0, "out": "", "cut": False, "late": False}
    rc, names, _ = self.runner.run(["docker", "ps", "--filter", f"label=ehs.ws={id}", "--format", "{{.Names}}"], timeout=20)
    base, names = f"ehs-ws-{id}", (names or "").split()
    if base not in names:
        raise RuntimeError("the workspace is not running")
    # (a language without a container of its own: the first container, which may well speak it)
    name = f"{base}-t-{tool}" if tool and f"{base}-t-{tool}" in names else base
    e = {"HOME": "/work/.home", "LANG": "C.UTF-8", "TERM": "dumb", "CI": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "PAGER": "cat", "PYTHONUNBUFFERED": "1",
         "EHS_HOME": f"/work/{repo}", **{k: str(v)[:2000] for k, v in (env or {}).items() if re.match(r"^[A-Z][A-Z0-9_]{0,60}$", k)}}
    argv = ["docker", "exec", "-i", "-w", f"/work/{repo}"]
    for k, v in e.items():
        argv += ["-e", f"{k}={v}"]
    # in the container `timeout` ends it with all it started; where there is none, the limit here ends at least the waiting
    inner = (f"[ -f .venv/bin/activate ] && . .venv/bin/activate; S=sh; command -v bash >/dev/null 2>&1 && S=bash; "
             f"if command -v timeout >/dev/null 2>&1; then exec timeout -k 5 {seconds} $S -c \"$0\"; else exec $S -c \"$0\"; fi")
    p = subprocess.Popen(argv + [name, "/bin/sh", "-c", inner, line], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    late = []
    t = threading.Timer(seconds + 10, lambda: (late.append(1), p.kill()))
    t.start()
    limit = max(1000, min(int(limit), 2_000_000))
    head, tail, cut = b"", b"", False                         # the beginning and the end are what one needs of a long output
    try:
        while True:
            part = p.stdout.read1(65536)
            if not part:
                break
            if len(head) < limit // 2:
                head += part
            else:
                tail += part
                if len(tail) > limit:
                    tail, cut = tail[-(limit // 2):], True
        rc = p.wait()
    finally:
        t.cancel()
        p.stdout.close()
    if len(head) + len(tail) > limit * 1.5:
        tail, cut = tail[-(limit // 2):], True
    out = head + (b"\n... (left out) ...\n" if cut else b"") + tail
    return {"rc": rc, "out": out.decode(errors="replace"), "cut": cut, "late": bool(late) or rc == 124}


INSPECT = "/var/lib/easyhotspot/static/ide/inspect.js"


def doors_text(ports, cert="/etc/easyhotspot/tls/cert.pem", key="/etc/easyhotspot/tls/key.pem"):
    return "\n".join([
        "# EasyHotSpot: pages beside the code: from a project's terminal, or a web app that is live — written by the box",
        # A live app (the box said $ehs_live, its own name) gets the request as if it was opened at that name: its checks of
        # who asks (Django: ALLOWED_HOSTS, CSRF) then fit. It never sees the box's own cookies.
        *[f"map ${'http_cookie' if n == 1 else f'ehs_ck{n - 1}'} $ehs_ck{n} {{ default ${'http_cookie' if n == 1 else f'ehs_ck{n - 1}'}; "
          f"\"~^(?<ehs_a{n}>.*?)(?:^|; *)ehs_[A-Za-z0-9_]+=[^;]*(?<ehs_b{n}>.*)$\" $ehs_a{n}$ehs_b{n}; }}" for n in range(1, 8)],
        "map $ehs_ck7 $ehs_ck { default $ehs_ck7; \"~(?:^|; *)ehs_[A-Za-z0-9_]+=\" \"\"; \"~^; *(?<ehs_b8>.*)$\" $ehs_b8; }",
        "map $ehs_live $ehs_cookie { default $ehs_ck; '' $http_cookie; }",
        "map $ehs_live $ehs_name { default $ehs_live; '' $http_host; }",
        "map \"$http_origin https://$http_host\" $ehs_same { default 0; \"~^(?<ehs_o>\\S+) (?P=ehs_o)$\" 1; }",
        # its own page asks: no Origin (the app may think it is on http), except for a socket, which wants one
        "map \"$ehs_live|$ehs_same|$http_upgrade\" $ehs_origin { default $http_origin; \"~^[^|]+\\|1\\|$\" ''; \"~^[^|]+\\|1\\|.\" https://$ehs_live; }",
        "map $http_referer $ehs_ref_path { default ''; \"~^https?://[^/]+(?<ehs_rp>/.*)$\" $ehs_rp; }",
        "map \"$ehs_live|$ehs_ref_path\" $ehs_referer { default https://$ehs_live$ehs_ref_path; \"~^\\|\" $http_referer; \"~\\|$\" ''; }",
        "map $ehs_live $ehs_from { default $remote_addr; '' ''; }", "map $ehs_live $ehs_proto { default https; '' ''; }",
        "map $http_upgrade $ehs_conn { default upgrade; '' close; }",
        "map $ehs_live $ehs_quiet { default \"The app gives no answer at this moment. It may be starting, or a new version takes its place.\"; "
        "'' \"The workspace is stopped. Open the project's terminal on the box: that starts it.\"; }", "server {",
        *[f"    listen {int(p)} ssl;" for p in ports],
        "    server_name _;", f"    ssl_certificate {cert};", f"    ssl_certificate_key {key};",
        "    client_max_body_size 200m;", "    access_log off;",
        "    # http:// to one of these ports: the same page with https://", "    error_page 497 =307 https://$http_host$request_uri;",
        "    location = /_ehs_preview {", "        internal;", "        proxy_pass http://127.0.0.1:8000/forge/preview-auth/;",
        "        proxy_pass_request_body off;", "        proxy_set_header Content-Length \"\";", "        proxy_set_header Host $host;",
        "        proxy_set_header Cookie $http_cookie;", "        proxy_set_header X-Real-IP $remote_addr;",
        "        proxy_set_header X-EHS-Door $server_port;", "    }",
        # the web IDE shows these pages beside the code: only the box's own pages may frame them, and a small script tells
        # the IDE what was clicked and what went wrong in the page (static/ide/inspect.js; it does nothing outside the IDE)
        "    location = /_ehs_ide.js { default_type application/javascript; add_header Cache-Control \"no-cache\"; alias " + INSPECT + "; }",
        "    location / {", "        auth_request /_ehs_preview;", "        proxy_set_header Accept-Encoding \"\";",
        "        proxy_hide_header X-Frame-Options;", "        proxy_hide_header Content-Security-Policy;",
        "        add_header Content-Security-Policy \"frame-ancestors 'self' https://$host https://$host:* http://$host http://$host:*\" always;",
        # what is shown beside the code is always what is there now: the browser asks again for every file (a style sheet
        # may say that it is good for five minutes, or for a year), and is told "the same as before" when it is
        "        proxy_hide_header Cache-Control;", "        proxy_hide_header Expires;", "        add_header Cache-Control \"no-cache\" always;",
        "        sub_filter_once on;", "        sub_filter '<head>' '<head><script src=\"/_ehs_ide.js\"></script>';",
        "        sub_filter '</head>' '<script src=\"/_ehs_ide.js\"></script></head>';", "        auth_request_set $ehs_ws $upstream_http_x_ehs_ws;",
        "        auth_request_set $ehs_ws_port $upstream_http_x_ehs_port;",
        "        auth_request_set $ehs_live $upstream_http_x_ehs_live;", "        auth_request_set $ehs_to $upstream_http_x_ehs_to;",
        "        proxy_pass $ehs_to$request_uri;", "        proxy_http_version 1.1;",
        "        proxy_set_header X-EHS-Port $ehs_ws_port;", "        proxy_set_header Upgrade $http_upgrade;",
        "        proxy_set_header Connection $ehs_conn;", "        proxy_set_header Host $ehs_name;", "        proxy_set_header Cookie $ehs_cookie;",
        "        proxy_set_header Origin $ehs_origin;", "        proxy_set_header Referer $ehs_referer;",
        "        proxy_set_header X-Real-IP $ehs_from;", "        proxy_set_header X-Forwarded-For $ehs_from;",
        "        proxy_set_header X-Forwarded-Proto $ehs_proto;", "        proxy_set_header X-Forwarded-Host $ehs_live;",
        "        proxy_redirect http://$ehs_name/ /;", "        proxy_redirect https://$ehs_name/ /;", "        proxy_cookie_domain ~. $host;",
        "        proxy_hide_header Strict-Transport-Security;", "        proxy_hide_header Clear-Site-Data;",
        "        proxy_buffering off;", "        proxy_read_timeout 1h;", "        proxy_send_timeout 1h;",
        "        error_page 401 403 500 = @ehs_no;", "        error_page 502 504 = @ehs_off;", "    }",
        "    location @ehs_no { default_type text/html; return 403 \"<h2>Not for you, or closed</h2>Sign in to the box in this "
        "browser, then open the page again from the project's terminal.\"; }",
        "    location @ehs_off { default_type text/html; add_header Cache-Control no-store always; return 502 \"<meta http-equiv=refresh "
        "content=4><h2>No answer</h2>$ehs_quiet\"; }", "}", ""])


def cmd_ws_doors(self):
    """The nginx site, once. A port another program holds is left out: nginx must never fail to start because of this."""
    old = self.runner.read(DOORS)
    have = {int(p) for p in re.findall(r"listen (\d+) ssl;", old or "")}
    taken = {p for p, _h in _listening(self.runner.read("/proc/net/tcp")) | _listening(self.runner.read("/proc/net/tcp6"), True)} - have
    text = doors_text([p for p in PORTS if p not in taken])
    # the firewall learns these ports at an Apply; until then the page says so instead of a browser that waits for nothing
    rc, rules, _e = self.runner.run(["nft", "list", "chain", "inet", "ehs", "input"], timeout=15)
    r = {"changed": old != text, "ports": [p for p in PORTS if p not in taken], "open": rc != 0 or "8200-8215" in (rules or "") or _dry(self)}
    if old == text:
        return r
    self.runner.write(DOORS, text, 0o644)
    rc, _o, err = self.runner.run(["nginx", "-t", "-q"], timeout=30)
    if rc != 0:
        self.runner.remove(DOORS) if old is None else self.runner.write(DOORS, old, 0o644)
        raise RuntimeError(f"nginx refused the site: {(err or '').strip()[-240:]}")
    self.runner.run(["systemctl", "reload", "nginx"], timeout=30)
    return r


def install():
    """The programs, from the installed code (their sudo rule is in agent/shell.py)."""
    src = Path(__file__).resolve().parent.parent / "packaging"
    for name in ("ehs-projshell", "ehs-wsrelay", "ehs-wsready"):
        tmp = f"{BIN}/.{name}.new"
        shutil.copyfile(src / name, tmp)
        os.chmod(tmp, 0o755)
        os.chown(tmp, 0, 0)
        os.replace(tmp, f"{BIN}/{name}")


COMMANDS = {k: v for k, v in globals().items() if k.startswith("cmd_ws_")}
LOCK_FREE = {"ws_ticket", "ws_state", "ws_files", "ws_read", "ws_write", "ws_mkdir", "ws_move", "ws_delete", "ws_exec"}
OWN = {"ws_stop": "ws", "ws_service_stop": "ws", "ws_doors": "docker"}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
