"""Project terminals (Code & pipelines › a project › Terminal) — the root side.

A workspace is a container per person and project (ehs-ws-<id>), with the code in a volume of its own. Other languages
and databases join its network, so they all share one "localhost". It gets no folder of the box, no Docker socket, few
capabilities, and limits.

* ws_ticket   checks everything and writes a one-time ticket (60 seconds) for /usr/local/sbin/ehs-projshell, which the
              web app runs through sudo in a pseudo-terminal. A ticket opens a project's terminal, never a root shell:
              its folder is not the one ehs-rootshell reads.
* ws_state    what runs, and which ports its programs opened      * ws_stop / ws_remove (remove: its files too)
* ws_doors    nginx in front of the pages being developed: ports 8200–8215, each asked of the box (who, which page)
"""
import json
import os
import re
import secrets
import shutil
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


def cmd_ws_state(self, id):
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


def doors_text(ports, cert="/etc/easyhotspot/tls/cert.pem", key="/etc/easyhotspot/tls/key.pem"):
    return "\n".join([
        "# EasyHotSpot: pages being developed in a project's terminal — written by the box", "server {",
        *[f"    listen {int(p)} ssl;" for p in ports],
        "    server_name _;", f"    ssl_certificate {cert};", f"    ssl_certificate_key {key};",
        "    client_max_body_size 200m;", "    access_log off;",
        "    # http:// to one of these ports: the same page with https://", "    error_page 497 =307 https://$http_host$request_uri;",
        "    location = /_ehs_preview {", "        internal;", "        proxy_pass http://127.0.0.1:8000/forge/preview-auth/;",
        "        proxy_pass_request_body off;", "        proxy_set_header Content-Length \"\";", "        proxy_set_header Host $host;",
        "        proxy_set_header Cookie $http_cookie;", "        proxy_set_header X-Real-IP $remote_addr;",
        "        proxy_set_header X-EHS-Door $server_port;", "    }",
        "    location / {", "        auth_request /_ehs_preview;", "        auth_request_set $ehs_ws $upstream_http_x_ehs_ws;",
        "        auth_request_set $ehs_ws_port $upstream_http_x_ehs_port;",
        f"        proxy_pass http://unix:{RUN}/$ehs_ws/in.sock:$request_uri;", "        proxy_http_version 1.1;",
        "        proxy_set_header X-EHS-Port $ehs_ws_port;", "        proxy_set_header Upgrade $http_upgrade;",
        "        proxy_buffering off;", "        proxy_read_timeout 1h;", "        proxy_send_timeout 1h;",
        "        error_page 401 403 500 = @ehs_no;", "        error_page 502 504 = @ehs_off;", "    }",
        "    location @ehs_no { default_type text/html; return 403 \"<h2>Not for you, or closed</h2>Sign in to the box in this "
        "browser, then open the page again from the project's terminal.\"; }",
        "    location @ehs_off { default_type text/html; return 502 \"<h2>The workspace is stopped</h2>Open the project's terminal on "
        "the box: that starts it.\"; }", "}", ""])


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
LOCK_FREE = {"ws_ticket", "ws_state"}
OWN = {"ws_stop": "ws", "ws_service_stop": "ws", "ws_doors": "docker"}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
