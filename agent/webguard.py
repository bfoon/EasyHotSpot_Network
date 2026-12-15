"""
The web guardian: the box's own pages always answer (System › Self-healing › Admin pages).

A thread of the root agent, every 30 s — it keeps going when the web app is the thing that is stuck:

1. It looks, end to end:
   * the web app itself      GET http://127.0.0.1:8000/healthz (gunicorn)
   * through nginx           GET http://127.0.0.1/healthz — what a browser gets
   * the firewall            the admin lifeline is in the rules in force (rules made before it existed: added now —
                             an Apply can never shut the admin page off)
   * who owns the files      what the box's console made (user ehsconsole) is given back to the web pages (user ehs)

2. Two bad looks in a row (one is not a trouble) and it finds out why, then repairs — each repair at most 3 times an
   hour, never while an update installs:
   * nginx stopped, or its settings broken → its last good settings back (kept each time all was well), started again;
     another web server on port 80 → stopped
   * the web app stopped or failing → why, from its log: files it may not write (ownership put right), disk full (space
     made), the database or Redis not answering (started again), something else on its port (ended) — then restarted;
     no answer at all (hung) → restarted

3. Meanwhile a browser gets "The box is repairing its pages" (nginx shows /ehs-rescue.html for 502/503/504): what was
   found, what is being done, reloading by itself — not an empty error.

4. Every incident — what failed, why, each repair and how it ended — is kept (Self-healing shows it) and goes to
   TapTap with the box's next check-in; not repaired after all that: TapTap support is asked (the app's side,
   apps/healing/services.py).
"""
import html
import http.client
import ipaddress
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

log = logging.getLogger("ehs.webguard")

DATA = Path(os.environ.get("EHS_DATA_DIR", "/var/lib/easyhotspot"))
RESCUE_DIR = DATA / "rescue"
GOOD_DIR = DATA / "webguard"
NGINX_SITE = Path("/etc/nginx/sites-available/easyhotspot.conf")
NGINX_PACKAGED = Path(os.environ.get("EHS_APP", "/opt/easyhotspot")) / "packaging" / "nginx" / "easyhotspot.conf"
APP = ("127.0.0.1", 8000)
FRONT = ("127.0.0.1", 80)
EVERY = 30
BAD_LOOKS = 2                    # bad looks in a row before it acts
TRIES_HOUR = 3                   # the same repair, at most, in an hour
SETTLE = 45                      # a service (re)started this recently: give it time
AFTER_FREEZE = 180               # this soon after the box froze, one bad look is enough (half-dead after a freeze)
OWNERS_EVERY = 600
KEEP = 30
WEB, CONSOLE = "ehs", "ehsconsole"
PRIVATE = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
OTHER_WEB = ("apache2", "lighttpd", "httpd", "caddy")

CAUSES = [
    ("owners", re.compile(r"Permission denied|PermissionError|insufficient permission|Operation not permitted"),
     "Files the web pages may not write (made by another user of the box)"),
    ("disk", re.compile(r"No space left on device|disk is full|database or disk is full"),
     "The disk is full"),
    ("database", re.compile(r"could not connect to server|connection to server at .* failed|OperationalError|"
                            r"database system is (starting up|shutting down)|Connection refused.*5432"),
     "The database does not answer"),
    ("redis", re.compile(r"Error \d+ connecting to [^ ]*:?6379|redis\.exceptions\.ConnectionError|"
                         r"Connection refused.*6379"),
     "Redis (the job queue) does not answer"),
    ("port", re.compile(r"Address already in use|\[Errno 98\]"),
     "Something else holds the web app's port"),
    ("code", re.compile(r"ModuleNotFoundError|ImportError|SyntaxError|ImproperlyConfigured"),
     "The web app's code does not start (a broken update?)"),
]


# ─────────────────────────── looking ───────────────────────────
def probe(addr, path="/healthz", timeout=8):
    """(HTTP status, text) — 0 and the error when nothing answers. No proxy, never: it is the box itself."""
    c = http.client.HTTPConnection(addr[0], addr[1], timeout=timeout)
    try:
        c.request("GET", path, headers={"Host": "127.0.0.1", "User-Agent": "ehs-webguard"})
        r = c.getresponse()
        return r.status, r.read(4000).decode(errors="replace")
    except (OSError, http.client.HTTPException) as e:
        return 0, f"{type(e).__name__}: {e}"[:300]
    finally:
        c.close()


def healthy(answer):
    code, text = answer
    return code == 200 and '"ok": true' in text.replace('"ok":true', '"ok": true')


class Guardian:
    def __init__(self, agent):
        self.agent = agent
        self.lock = threading.Lock()
        self.owners_at = 0.0

    # -- state
    @property
    def st(self):
        s = self.agent.state.setdefault("web", {})
        s.setdefault("incidents", [])
        s.setdefault("tries", {})
        return s

    def save(self):
        try:
            self.agent._save()
        except Exception:                                # noqa: BLE001
            pass

    def run(self, cmd, timeout=30):
        return self.agent.runner.run(cmd, timeout=timeout)

    def open_incident(self):
        inc = self.st["incidents"]
        return inc[-1] if inc and inc[-1].get("state") == "open" else None

    def step(self, inc, what, ok=True, detail=""):
        inc["steps"].append({"at": time.time(), "what": what, "ok": bool(ok), **({"detail": detail[:300]}
                                                                                 if detail else {})})
        del inc["steps"][:-20]
        inc["reported"] = False
        log.warning("web guardian: %s%s", what, f" — {detail[:120]}" if detail else "")

    def restart(self, inc, unit, name, timeout=60):
        """Start `unit` again; the step says whether it did."""
        rc, _, err = self.run(f"systemctl restart {unit}.service", timeout=timeout)
        self.step(inc, f"{name} started again" if rc == 0 else f"{name} did not start", rc == 0, err)
        return rc == 0

    def may(self, fix, now):
        t = [x for x in self.st["tries"].get(fix, []) if now - x < 3600]
        self.st["tries"][fix] = t
        return len(t) < TRIES_HOUR

    def tried(self, fix, now):
        self.st["tries"].setdefault(fix, []).append(now)

    def updating(self):
        try:
            from agent.heal import UPD_STATUS
            return json.loads(UPD_STATUS.read_text()).get("state") in ("running", "rebooting")
        except (OSError, ValueError, ImportError):
            return False

    # -- facts
    def unit(self, name):
        """{ActiveState, SubState, since (seconds ago it entered its state)}."""
        rc, out, _ = self.run(f"systemctl show -p ActiveState,SubState,ActiveEnterTimestampMonotonic,"
                              f"InactiveEnterTimestampMonotonic {name}.service", timeout=10)
        d = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        try:
            entered = int(d.get("ActiveEnterTimestampMonotonic") or 0) / 1e6
            since = time.monotonic() - entered if entered else 1e9
        except ValueError:
            since = 1e9
        return {"state": d.get("ActiveState", "unknown"), "sub": d.get("SubState", ""), "since": since}

    def journal(self, unit, n=80):
        _, out, _ = self.run(f"journalctl -u {unit}.service -n {n} --no-pager -o cat 2>/dev/null", timeout=15)
        return out or ""

    def port_holder(self, port):
        """(process name, pid) listening on `port`, or ("", 0)."""
        _, out, _ = self.run(f"ss -ltnpH 'sport = :{port}'", timeout=10)
        m = re.search(r'users:\(\("([^"]+)",pid=(\d+)', out or "")
        return (m.group(1), int(m.group(2))) if m else ("", 0)

    # ─────────────────────────── the round ───────────────────────────
    def tick(self, now=None, force=False):
        """One look (and the repairs it calls for). → the status."""
        now = now or time.time()
        with self.lock:
            if getattr(self.agent, "restoring", False) or self.updating():
                return self.status()
            self.firewall(now)
            if now - self.owners_at >= OWNERS_EVERY:
                self.owners_at = now
                self.fix_owners()
            app, front = probe(APP), probe(FRONT)
            self.st["last"] = {"at": now, "app": app[0], "front": front[0],
                               "app_text": "" if healthy(app) else app[1][:200],
                               "front_text": "" if healthy(front) else front[1][:200]}
            kick = getattr(self.agent, "_web_kick", None)
            froze = kick if kick and now - kick[0] < AFTER_FREEZE else None
            if healthy(front) and healthy(app):
                self.st["bad"] = 0
                inc = self.open_incident()
                if inc:
                    inc.update(state="fixed", ended=now, reported=False)
                    self.step(inc, "The pages answer again")
                self.st["status"] = "ok"
                self.keep_good(now)
            else:
                self.st["bad"] = self.st.get("bad", 0) + 1
                if self.st.get("status") in ("ok", "unknown", None):
                    self.st["status"] = "checking"          # one bad answer: it looks again before it acts
                if self.st["bad"] >= BAD_LOOKS or force or froze:
                    self.repair(app, front, now, after=froze[1] if froze else "")
            self.rescue_page()
            self.save()
            return self.status()

    # ─────────────────────────── repairing ───────────────────────────
    def repair(self, app, front, now, after=""):
        inc = self.open_incident()
        if inc is None:
            inc = {"id": f"web-{int(now)}", "started": now, "state": "open", "steps": [], "reported": False,
                   "title": "The admin pages do not answer", "cause": "", **({"after": after} if after else {})}
            self.st["incidents"].append(inc)
            del self.st["incidents"][:-KEEP]
        self.st["status"] = "repairing"
        if healthy(app):
            inc["title"] = "The web server (nginx) does not show the pages"
            did = self.repair_nginx(inc, now)
        else:
            did = self.repair_app(inc, app, now)
        if not did:
            # nothing left to try this hour: TapTap support hears it (the app's side asks), the owner sees it
            self.st["status"] = "down"
            if not inc.get("stuck"):
                inc["stuck"] = now
                self.step(inc, "Repairs did not bring the pages back — TapTap support is told", ok=False)

    def repair_nginx(self, inc, now):
        u = self.unit("nginx")
        if u["state"] == "activating" or (u["state"] == "active" and u["since"] < SETTLE):
            return True
        who, pid = self.port_holder(80)
        if who and who != "nginx" and self.may("port80", now):
            self.tried("port80", now)
            inc["cause"] = f"Another program ({who}) took port 80"
            if who in OTHER_WEB:
                rc, _, err = self.run(f"systemctl disable --now {who}.service", timeout=60)
                self.step(inc, f"{who} stopped and switched off (it held port 80)", rc == 0, err)
            else:
                self.step(inc, f"{who} (pid {pid}) holds port 80 — not a web server the box knows: left alone",
                          False)
            self.restart(inc, "nginx", "nginx")
            return True
        rc, out, err = self.run("nginx -t 2>&1", timeout=30)
        if rc != 0:
            inc["cause"] = "The web server's settings are broken"
            if not self.may("nginx-restore", now):
                return False
            self.tried("nginx-restore", now)
            broken = GOOD_DIR / "broken-easyhotspot.conf"
            if not broken.exists():                  # the first broken ones are kept aside (what went wrong)
                self.run(f"mkdir -p {GOOD_DIR} && cp -a {NGINX_SITE} {broken}", timeout=10)
            for what, how in (("its last good settings", self.put_good), ("the settings this version ships with",
                                                                           self.put_packaged)):
                if not how():
                    continue
                rc2, o2, _ = self.run("nginx -t 2>&1", timeout=30)
                if rc2 == 0:
                    self.step(inc, f"The web server's settings were broken: {what} put back (the broken ones kept "
                                   "aside)", True, (out or err)[-300:])
                    self.restart(inc, "nginx", "nginx")
                    return True
            self.step(inc, "The web server's settings are broken, and neither its last good settings nor the ones "
                           "this version ships with pass", False, (out or err)[-300:])
            return False
        if self.may("nginx", now):
            self.tried("nginx", now)
            inc["cause"] = inc["cause"] or ("The web server stopped" if u["state"] != "active"
                                            else "The web server does not pass the pages on")
            self.restart(inc, "nginx", "nginx")
            return True
        return False

    def repair_app(self, inc, app, now):
        u = self.unit("ehs-web")
        if u["state"] == "activating" or (u["state"] == "active" and u["since"] < SETTLE):
            return True
        text = self.journal("ehs-web")
        cause = next((c for c in CAUSES if c[1].search(text)), None)
        if u["state"] == "active" and app[0] == 0 and "timed out" in app[1]:
            cause = ("hung", None, "The web app does not answer (stuck)")
        inc["title"] = "The admin pages do not answer"
        if cause:
            inc["cause"] = cause[2]
            inc["log"] = "\n".join(text.strip().splitlines()[-12:])[-1500:]
        elif u["state"] != "active":
            inc["cause"] = inc["cause"] or "The web app stopped"
            inc["log"] = "\n".join(text.strip().splitlines()[-12:])[-1500:]
        key = cause[0] if cause else "restart"
        if key == "owners" and self.may("owners", now):
            self.tried("owners", now)
            n = self.fix_owners()
            self.step(inc, f"Files given back to the web pages ({n} changed)")
        elif key == "disk" and self.may("disk", now):
            self.tried("disk", now)
            self.step(inc, "Space made: " + self.free_space())
        elif key == "database" and self.may("database", now):
            self.tried("database", now)
            self.restart(inc, "postgresql", "The database", timeout=120)
        elif key == "redis" and self.may("redis", now):
            self.tried("redis", now)
            self.restart(inc, "redis-server", "Redis")
        elif key == "port" and self.may("port8000", now):
            self.tried("port8000", now)
            who, pid = self.port_holder(APP[1])
            if pid and u["state"] != "active" and who in ("gunicorn", "python", "python3"):
                rc, _, err = self.run(f"kill {pid}", timeout=10)
                self.step(inc, f"A leftover web app process ({who}, pid {pid}) ended", rc == 0, err)
        elif key == "code":
            if not any("code does not start" in s["what"] for s in inc["steps"]):
                self.step(inc, "The web app's code does not start — Updates › roll back, or TapTap support", False,
                          inc.get("log", "")[-300:])
        if not self.may("web", now):
            return False
        self.tried("web", now)
        self.restart(inc, "ehs-web", "The web app", timeout=90)
        return True

    # ─────────────────────────── the helpers that repair ───────────────────────────
    def fix_owners(self):
        """Files the console made (user ehsconsole) → the web pages' (user ehs); the git repositories shared by the
        group. → how many were changed."""
        rc, _, _ = self.run(f"id -u {CONSOLE} >/dev/null 2>&1 && id -u {WEB} >/dev/null 2>&1", timeout=5)
        if rc != 0 or not DATA.is_dir():
            return 0
        d = str(DATA)
        _, out, _ = self.run(f"find {d} -xdev \\( -path {d}/cdn -o -path {d}/cache \\) -prune -o -user {CONSOLE} "
                             f"-print 2>/dev/null | head -5000", timeout=120)
        paths = [p for p in (out or "").splitlines() if p.startswith(d)]
        for i in range(0, len(paths), 200):
            self.run("chown -h ehs:ehs -- " + " ".join("'" + p.replace("'", "'\\''") + "'"
                                                       for p in paths[i:i + 200]), timeout=60)
        repos = DATA / "forge" / "repos"
        if repos.is_dir():
            r = str(repos)
            self.run(f"chgrp -R -h ehs {r} && chmod -R g+rwX {r} && find {r} -type d -exec chmod g+s {{}} +",
                     timeout=120)
        if paths:
            log.info("web guardian: %d file(s) given back to the web pages", len(paths))
        return len(paths)

    def free_space(self):
        done = []
        rc, _, _ = self.run("journalctl --vacuum-size=200M >/dev/null 2>&1", timeout=60)
        done.append("old system logs trimmed" if rc == 0 else "")
        rc, _, _ = self.run("apt-get clean >/dev/null 2>&1", timeout=60)
        done.append("package downloads removed" if rc == 0 else "")
        self.run(f"find {DATA}/tmp /tmp -xdev -type f -mtime +1 -delete 2>/dev/null", timeout=60)
        done.append("old temporary files removed")
        return ", ".join(x for x in done if x)

    def keep_good(self, now):
        """All is well: nginx's settings are kept as the last good ones when they changed — only when they pass
        `nginx -t` (a running nginx keeps old settings in memory: pages answering do not prove the file is good)."""
        try:
            good = GOOD_DIR / "easyhotspot.conf"
            if not NGINX_SITE.exists():
                return
            cur = NGINX_SITE.read_bytes()
            if good.exists() and good.read_bytes() == cur:
                return
            rc, _, _ = self.run("nginx -t 2>&1", timeout=30)
            if rc != 0:
                return
            GOOD_DIR.mkdir(parents=True, exist_ok=True)
            good.write_bytes(cur)
            self.st["good_at"] = now
            try:
                (GOOD_DIR / "broken-easyhotspot.conf").unlink()
            except OSError:
                pass
        except OSError:
            pass

    def put_good(self):
        good = GOOD_DIR / "easyhotspot.conf"
        if not good.exists():
            return False
        rc, _, _ = self.run(f"cp -a {good} {NGINX_SITE}", timeout=10)
        return rc == 0

    def put_packaged(self):
        """The settings this version ships with, with this box's portal name (as the updater does)."""
        try:
            text = NGINX_PACKAGED.read_text()
        except OSError:
            return False
        cur = ""
        for p in (NGINX_SITE, GOOD_DIR / "broken-easyhotspot.conf"):
            try:
                cur = p.read_text()
            except OSError:
                continue
            if "/portal/" in cur:
                break
        m = re.search(r"return 302 http://([^/\s]+)/portal/", cur)
        host = m.group(1) if m and re.match(r"^[A-Za-z0-9.-]{1,253}$", m.group(1)) else "login.hotspot"
        try:
            NGINX_SITE.write_text(text.replace("__PORTAL_HOST__", host))
        except OSError:
            return False
        return True

    # ─────────────────────────── the firewall's lifeline ───────────────────────────
    def firewall(self, now):
        """Rules in force from before the admin lifeline existed: it is added now, the way the builder would."""
        last = (self.agent.state.get("last_bundle") or {}).get("nft") or ""
        if not last or "admin_lifeline" in last or self.st.get("lifeline_added") == hash(last):
            return
        rc, _, _ = self.run("nft list set inet ehs admin_lifeline >/dev/null 2>&1", timeout=10)
        if rc == 0:
            return
        sources = runtime_lifeline(last, self.st.get("admins") or [])
        if not sources:
            self.st["lifeline_added"] = hash(last)
            return
        _, out, _ = self.run("nft -a list chain inet ehs input", timeout=10)
        m = re.search(r"ct state established,related accept # handle (\d+)", out or "")
        where = f"position {m.group(1)} " if m else ""
        script = (f"add set inet ehs admin_lifeline {{ type ipv4_addr; flags interval; auto-merge; "
                  f"elements = {{ {', '.join(sources)} }}; }}\n"
                  f"add rule inet ehs input {where}ip saddr @admin_lifeline tcp dport {{ 80, 443 }} counter accept "
                  f"comment \"admin lifeline\"\n")
        rc, _, err = self.agent.runner.run("nft -f -", input_text=script, timeout=15)
        self.st["lifeline_added"] = hash(last)
        inc = {"id": f"fw-{int(now)}", "started": now, "ended": now, "state": "fixed", "reported": False,
               "title": "The firewall could shut the admin page off",
               "cause": "The rules in force leave no way to the admin page from the network above the box",
               "steps": []}
        self.step(inc, "Admin lifeline added: the page opens from " + ", ".join(sources), rc == 0, err)
        self.st["incidents"].append(inc)
        del self.st["incidents"][:-KEEP]

    # ─────────────────────────── what a browser sees meanwhile ───────────────────────────
    def rescue_page(self):
        inc = self.open_incident()
        try:
            RESCUE_DIR.mkdir(parents=True, exist_ok=True)
            os.chmod(RESCUE_DIR, 0o755)
            p = RESCUE_DIR / "ehs-rescue.html"
            text = render_rescue(inc, self.st.get("status", "ok"))
            if not p.exists() or p.read_text() != text:      # written only when it changes (SD cards wear)
                p.write_text(text)
                os.chmod(p, 0o644)
        except OSError:
            pass

    def status(self):
        st = self.st
        return {"status": st.get("status", "unknown"), "last": st.get("last") or {},
                "incidents": st.get("incidents", [])[-KEEP:], "good_at": st.get("good_at")}


def runtime_lifeline(nft_text, admins):
    """From rules made before the lifeline existed: the sources it needs. The private network above the box when no
    office network can reach the admin page (every network that may is a hotspot) and remote management is off."""
    hs = set()
    for m in re.finditer(r"iifname (\{[^}]*\}|\"[^\"]+\"|\S+) tcp dport 80 counter redirect to", nft_text):
        hs |= _names(m.group(1))
    office = False
    for m in re.finditer(r"iifname (\{[^}]*\}|\"[^\"]+\"|\S+) tcp dport (\{[^}]*\}|\d+) accept\s*$", nft_text, re.M):
        if re.search(r"\b80\b", m.group(2)) and _names(m.group(1)) - hs:
            office = True
    remote = "remote management" in nft_text
    out = []
    for a in admins or []:                          # they go into an nft command: real private addresses only
        try:
            ip = ipaddress.ip_address(str(a).strip())
        except ValueError:
            continue
        if ip.version == 4 and ip.is_private and not ip.is_loopback and str(ip) not in out:
            out.append(str(ip))
    if not office and not remote:
        nets = [ipaddress.ip_network(n) for n in PRIVATE]
        out = list(PRIVATE) + [a for a in out if not any(ipaddress.ip_address(a) in n for n in nets)]
    return out


def _names(spec):
    """Interface names in an nft `iifname` match: "eth1" or { "eth1", "eth2" }."""
    return {a or b for a, b in re.findall(r'"([^"]+)"|([\w.@-]+)', spec.strip("{} "))}


def render_rescue(inc, status):
    """The page nginx shows for 502/503/504: plain, readable on a phone, reloading itself."""
    e = html.escape
    if inc:
        steps = "".join(f"<li class=\"{'ok' if s.get('ok') else 'no'}\">{time.strftime('%H:%M:%S', time.localtime(s['at']))}"
                        f" — {e(s['what'])}</li>" for s in inc.get("steps", [])[-8:])
        cause = e(inc.get("cause") or "Finding out why…")
        body = (f"<p class=\"why\"><b>Why:</b> {cause}</p><ol>{steps}</ol>"
                + ("<p class=\"down\">The box could not repair it by itself: TapTap support has been told. On the box's "
                   "own screen, option 22 shows its health and option 23 restarts the hotspot service.</p>"
                   if status == "down" else ""))
    else:
        body = "<p>The box restarts its pages — they are back in a moment.</p>"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="15">
<title>EasyHotSpot — repairing its pages</title><style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#f4f6f3;color:#1d2a24;margin:0;
display:flex;min-height:100vh;align-items:center;justify-content:center}}
main{{background:#fff;border-radius:18px;box-shadow:0 8px 30px #0001;padding:28px;max-width:560px;margin:16px}}
h1{{font-size:1.3rem;margin:0 0 6px}} .sub{{color:#5b6b62;margin:0 0 14px}} ol{{padding-left:20px;color:#33433a}}
li.no{{color:#b42318}} .why{{background:#f1f7f3;border-radius:10px;padding:10px 12px}} .down{{color:#b42318}}
.spin{{display:inline-block;width:14px;height:14px;border:2px solid #1f8a5b;border-right-color:transparent;
border-radius:50%;animation:s 1s linear infinite;vertical-align:-2px;margin-right:6px}}@keyframes s{{to{{transform:rotate(360deg)}}}}
</style></head><body><main><h1><span class="spin"></span>The box is repairing its pages</h1>
<p class="sub">This page reloads by itself every 15 seconds. Customers already online keep their internet.</p>{body}
</main></body></html>"""


# ─────────────────────────── the agent's side ───────────────────────────
def _guardian(agent):
    g = getattr(agent, "_webguard", None)
    if g is None:
        g = agent._webguard = Guardian(agent)
    return g


def loop(agent):
    """The guardian's own thread: a repair (seconds) never holds up the health watch's beat (its watchdog pings).
    A round every 30 s — at once when the health watch saw the box freeze."""
    g = _guardian(agent)
    time.sleep(20)                                   # let the box start first
    seen = None
    while True:
        try:
            g.tick()
        except Exception:                            # noqa: BLE001
            log.exception("web guardian round failed")
        end = time.time() + EVERY
        while time.time() < end:
            time.sleep(5)
            kick = getattr(agent, "_web_kick", None)
            if kick and kick is not seen:
                seen = kick
                break


def start(agent):
    if getattr(agent, "_webguard_thread", None):
        return
    t = threading.Thread(target=loop, args=(agent,), daemon=True, name="webguard")
    agent._webguard_thread = t
    t.start()


def cmd_web_status(self):
    return _guardian(self).status()


def cmd_web_repair(self, by=""):
    """Look now and repair what is wrong (the console's option, the Self-healing page's button)."""
    g = _guardian(self)
    g.st["bad"] = BAD_LOOKS
    return g.tick(force=True)


def cmd_web_fix_owners(self):
    return {"changed": _guardian(self).fix_owners()}


def cmd_web_reported(self, ids):
    """The app sent these incidents to TapTap."""
    g = _guardian(self)
    ids = set(ids or [])
    for i in g.st["incidents"]:
        if i.get("id") in ids:
            i["reported"] = True
    g.save()
    return {"ok": True}


def cmd_web_admins(self, ips):
    """Where admins signed in from lately (the app's list): the runtime lifeline keeps them in."""
    _guardian(self).st["admins"] = [str(x)[:45] for x in (ips or [])][:32]
    return {"ok": True}


COMMANDS = {"cmd_web_status": cmd_web_status, "cmd_web_repair": cmd_web_repair,
            "cmd_web_fix_owners": cmd_web_fix_owners, "cmd_web_reported": cmd_web_reported,
            "cmd_web_admins": cmd_web_admins}
LOCK_FREE = {"web_status", "web_repair", "web_fix_owners", "web_reported", "web_admins"}


def attach(agent_cls):
    for name, fn in COMMANDS.items():
        setattr(agent_cls, name, fn)
