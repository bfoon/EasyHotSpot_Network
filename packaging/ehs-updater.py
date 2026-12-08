#!/usr/bin/env python3
"""
EasyHotSpot updater — runs as root, standard library only, outside the code it replaces.

    ehs-updater.py stage   --repo OWNER/NAME --sha SHA        download + verify into a root-only folder
    ehs-updater.py install --sha SHA [--reboot] [--trigger T]  backup, install, migrate, restart, self-test
    ehs-updater.py verify  [--pending]                        self-test (after a reboot: finish the update)
    ehs-updater.py rollback [--to SHA]                        go back to the code + database before an update
    ehs-updater.py refresh                                    finish a hand update (git pull / git am): service
                                                              files, packages, migrations, restart, self-test
    ehs-updater.py status                                     print the status as JSON

The web app (user `ehs`) never writes code that root runs: it asks the agent, the agent copies this
script to /run and starts it with systemd-run, and this script downloads the exact commit (by SHA)
from GitHub over HTTPS into /var/lib/easyhotspot-updates/staging — a folder only root can write.

Install = preflight (syntax + Django check of the new code) → snapshot of code and database → sync
code → Python packages → systemd units → migrations → static files → restart (services, or a full
reboot) → self-test (services, agent, web, portal, firewall) → migrations again if any are pending →
done.  Any failure after the snapshot rolls code and database back and restarts the old version.
"""
import argparse
import datetime
import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request

APP = os.environ.get("EHS_APP", "/opt/easyhotspot")
ETC = os.environ.get("EHS_ETC", "/etc/easyhotspot")
UPD = os.environ.get("EHS_UPDATES", "/var/lib/easyhotspot-updates")
API = os.environ.get("EHS_UPDATE_API", "https://api.github.com")
AGENT_SOCK = os.environ.get("EHS_AGENT_SOCKET", "/run/easyhotspot/agent.sock")
SERVICES = ["ehs-agent", "ehs-web", "ehs-worker", "ehs-beat", "ehs-rosapi", "ehs-secd", "ehs-ai-worker", "ehs-radius"]
DB_USERS = ["ehs-web", "ehs-worker", "ehs-beat", "ehs-rosapi", "ehs-secd", "ehs-ai-worker", "ehs-radius"]
EXCLUDE = ["venv", "var", ".git", "__pycache__", "*.pyc", "RELEASE.json", ".env"]
KEEP_SNAPSHOTS = 3

STATUS = os.path.join(UPD, "status.json")
STAGING = os.path.join(UPD, "staging")
SNAP = os.path.join(UPD, "rollback")
LOGS = os.path.join(UPD, "logs")
PENDING = os.path.join(UPD, "pending.json")
TOKEN = os.path.join(UPD, "token")


# ======================================================================= plumbing
class Fail(Exception):
    pass


class Run:
    """Status + log of one operation, written as it goes so the web page can follow it."""

    def __init__(self, action, sha=None, **extra):
        os.makedirs(LOGS, exist_ok=True)
        now = datetime.datetime.now(datetime.timezone.utc)
        self.log_path = os.path.join(LOGS, f"{now:%Y%m%d-%H%M%S}-{action}-{(sha or 'x')[:10]}.log")
        self.st = {"action": action, "state": "running", "sha": sha, "phase": "", "phases": [],
                   "started": now.isoformat(), "finished": None, "error": "", "log": self.log_path}
        self.st.update(extra)
        self._t = None
        self.save()

    def log(self, msg):
        line = f"{datetime.datetime.now():%H:%M:%S} {msg}"
        print(line, flush=True)
        with open(self.log_path, "a") as f:
            f.write(line + "\n")

    def save(self):
        write_json(STATUS, self.st, mode=0o644)

    def phase(self, name, label):
        self.end_phase(True)
        self.st["phase"] = name
        self.st["phases"].append({"name": name, "label": label, "ok": None, "secs": None})
        self._t = time.monotonic()
        self.log(f"== {label}")
        self.save()

    def end_phase(self, ok, note=""):
        if self.st["phases"] and self.st["phases"][-1]["ok"] is None and self._t is not None:
            p = self.st["phases"][-1]
            p["ok"], p["secs"] = ok, round(time.monotonic() - self._t, 1)
            if note:
                p["note"] = note[-400:]
            self.save()

    def done(self, state, error=""):
        self.end_phase(state != "failed", error if state == "failed" else "")
        self.st.update(state=state, error=error[-2000:],
                       finished=datetime.datetime.now(datetime.timezone.utc).isoformat())
        self.save()
        self.log(f"== {state}{': ' + error if error else ''}")


def write_json(path, data, mode=0o600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, default=str)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def sh(cmd, run=None, check=True, timeout=1800, env=None, cwd=None):
    if run:
        run.log("$ " + (cmd if isinstance(cmd, str) else " ".join(cmd)))
    p = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, timeout=timeout,
                       env=env, cwd=cwd)
    out = (p.stdout or "") + (p.stderr or "")
    if run and out.strip():
        for line in out.strip().splitlines()[-40:]:
            run.log("  " + line)
    if check and p.returncode != 0:
        raise Fail(f"`{cmd if isinstance(cmd, str) else ' '.join(cmd)}` failed ({p.returncode}): "
                   f"{out.strip().splitlines()[-1] if out.strip() else ''}")
    return p.returncode, out


def app_env():
    env = dict(os.environ)
    try:
        with open(os.path.join(ETC, "ehs.env")) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return env


def django(args, run, cwd=APP, check=True, timeout=1800):
    py = os.path.join(APP, "venv", "bin", "python")
    cmd = ["runuser", "-u", "ehs", "--", py, "manage.py"] + args if os.geteuid() == 0 else [py, "manage.py"] + args
    return sh(cmd, run, check=check, timeout=timeout, env=app_env(), cwd=cwd)


def lock():
    os.makedirs(UPD, exist_ok=True)
    os.chmod(UPD, 0o755)
    fd = os.open(os.path.join(UPD, ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("another update operation is running")
    return fd


def installed():
    return read_json(os.path.join(APP, "RELEASE.json"), {}) or {}


# ======================================================================= stage
def _headers():
    headers = {"User-Agent": "EasyHotSpot-Updater", "Accept": "application/vnd.github+json"}
    try:
        with open(TOKEN) as f:
            tok = f.read().strip()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
    except OSError:
        pass
    return headers


def http_get(url, dest=None, timeout=60):
    req = urllib.request.Request(url, headers=_headers())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if dest is None:
            return r.read()
        with open(dest, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        return dest


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def _final_url(url):
    """GitHub answers /tarball/<sha> with a redirect to codeload; resolve it once, so retries skip the API
    (and its rate limit) and the token is not sent to the download host."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers=_headers()), timeout=30) as r:
            return url, True                       # no redirect: download from here, with the token
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
            return e.headers["Location"], False
        raise


def download(url, dest, run=None, attempts=10, stall=60):
    """Download that survives a slow or dropping line: resumes where it broke off (HTTP Range) when the
    server allows it, else starts that file again; waits longer after each failure; stops on a stall.
    The archive is checked (complete gzip + tar) before it is accepted."""
    import http.client
    say = (run.log if run else print)
    try:
        target, with_token = _final_url(url)
    except Exception as e:                         # can't resolve: let the normal request follow redirects
        say(f"could not resolve the download address ({e}); using it as is")
        target, with_token = url, True
    last_note = 0.0
    for attempt in range(1, attempts + 1):
        have = os.path.getsize(dest) if os.path.exists(dest) else 0
        headers = _headers() if with_token else {"User-Agent": "EasyHotSpot-Updater"}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            req = urllib.request.Request(target, headers=headers)
            with urllib.request.urlopen(req, timeout=stall) as r:
                code = getattr(r, "status", 200)
                if have and code == 206:
                    mode = "ab"
                    say(f"resuming at {have / 1e6:.2f} MB")
                else:
                    if have:
                        say("the server can't resume this file — starting it again")
                    mode, have = "wb", 0
                total = r.headers.get("Content-Length")
                total = (int(total) + have) if total and total.isdigit() else None
                with open(dest, mode) as f:
                    while True:
                        chunk = r.read(64 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        have += len(chunk)
                        now = time.monotonic()
                        if now - last_note > 15:
                            last_note = now
                            say(f"… {have / 1e6:.1f} MB" + (f" of {total / 1e6:.1f} MB" if total else ""))
            if total and have < total:
                raise http.client.IncompleteRead(b"", total - have)
            with tarfile.open(dest, "r:gz") as t:      # whole archive readable = complete
                for _ in t:
                    pass
            return dest
        except urllib.error.HTTPError as e:
            if e.code == 416:                          # asked past the end: the file was complete or changed
                os.remove(dest)
            elif e.code in (401, 403, 404):
                raise Fail(f"GitHub answered {e.code} for the download — private repository? check the token")
            err = f"HTTP {e.code}"
        except (tarfile.TarError, EOFError, OSError, ValueError) as e:
            if isinstance(e, (tarfile.TarError, EOFError)) or "Compressed file ended" in str(e):
                err = "the archive arrived damaged"
                try:
                    os.remove(dest)                    # a damaged file can't be resumed
                except OSError:
                    pass
            else:
                err = f"{e.__class__.__name__}: {e}"
        except http.client.HTTPException as e:
            err = f"connection broke off ({e.__class__.__name__})"
        if attempt == attempts:
            raise Fail(f"download failed {attempts} times — the internet line is too unstable right now ({err}). "
                       "It continues where it stopped when you try again.")
        wait = min(10 * attempt, 60)
        have = os.path.getsize(dest) if os.path.exists(dest) else 0
        say(f"try {attempt}/{attempts} stopped at {have / 1e6:.2f} MB: {err} — again in {wait} s")
        time.sleep(wait)


def safe_extract(tar_path, dest):
    """Extract a GitHub tarball, dropping its top folder; refuse anything that escapes `dest`."""
    os.makedirs(dest, exist_ok=True)
    root = os.path.realpath(dest)
    with tarfile.open(tar_path, "r:gz") as t:
        for m in t.getmembers():
            parts = m.name.split("/", 1)
            if len(parts) < 2 or not parts[1]:
                continue
            rel = parts[1]
            target = os.path.realpath(os.path.join(root, rel))
            if not (target == root or target.startswith(root + os.sep)):
                raise Fail(f"unsafe path in the download: {m.name}")
            if m.issym() or m.islnk():
                link = os.path.realpath(os.path.join(os.path.dirname(target), m.linkname))
                if not link.startswith(root + os.sep):
                    raise Fail(f"unsafe link in the download: {m.name}")
            if m.isdev() or m.isfifo():
                continue
            m.name = rel
            if hasattr(tarfile, "tar_filter"):
                t.extract(m, root, set_attrs=False, filter="tar")
            else:
                t.extract(m, root, set_attrs=False)
    # predictable permissions whatever the archive says: dirs 755, files 644, scripts 755.
    # Scripts are recognised by their "#!" line, not by the archive's mode bits: a repository uploaded from
    # Windows loses the executable bits, and dnsmasq refuses a dhcp-script that is not executable.
    for d, dirs, files in os.walk(root):
        os.chmod(d, 0o755)
        for fn in files:
            fp = os.path.join(d, fn)
            if not os.path.islink(fp):
                os.chmod(fp, 0o755 if _is_script(fp) else 0o644)


def _is_script(fp):
    try:
        with open(fp, "rb") as f:
            return f.read(2) == b"#!"
    except OSError:
        return False


def changes(new, old=APP):
    """What an update touches — shown to the admin and used to decide which steps are needed."""
    def files(base, sub):
        out = set()
        for d, dirs, fs in os.walk(os.path.join(base, sub)):
            dirs[:] = [x for x in dirs if x not in ("__pycache__",)]
            for fn in fs:
                if not fn.endswith(".pyc"):
                    out.add(os.path.relpath(os.path.join(d, fn), base))
        return out

    def same(rel):
        a, b = os.path.join(new, rel), os.path.join(old, rel)
        try:
            with open(a, "rb") as fa, open(b, "rb") as fb:
                return fa.read() == fb.read()
        except OSError:
            return False
    migs = sorted(f for f in files(new, "apps") if "/migrations/" in f and f.endswith(".py")
                  and not f.endswith("__init__.py") and not os.path.exists(os.path.join(old, f)))
    changed = {"migrations": migs,
               "requirements": not same("requirements.txt"),
               "units": sorted(f for f in files(new, "packaging/systemd") if not same(f)),
               "engine": sorted(f for f in files(new, "engine") | files(new, "agent") if not same(f)),
               "config_builder": not same("apps/core/services/config_builder.py"),
               "updater": not same("packaging/ehs-updater.py")}
    changed["needs_apply"] = bool(changed["engine"] or changed["config_builder"])
    return changed


def stage(repo, sha, run=None):
    run = run or Run("stage", sha, repo=repo)
    try:
        if not (sha and all(c in "0123456789abcdef" for c in sha.lower()) and 7 <= len(sha) <= 40):
            raise Fail("bad commit id")
        dest = os.path.join(STAGING, sha)
        meta = read_json(os.path.join(dest, ".ehs-stage.json"))
        if meta and meta.get("sha") == sha and meta.get("ok"):
            run.log("already staged")
            run.st["changes"] = meta.get("changes")
            run.done("staged")
            return dest
        os.makedirs(STAGING, exist_ok=True)
        os.chmod(STAGING, 0o755)          # root writes, the web app may read (Django check of new code)
        for old in os.listdir(STAGING):               # keep one staged release (and its partial download)
            if old not in (sha, f"{sha}.tar.gz"):
                shutil.rmtree(os.path.join(STAGING, old), ignore_errors=True)
        run.phase("download", f"Downloading {repo}@{sha[:10]}")
        tgz = os.path.join(STAGING, f"{sha}.tar.gz")
        api = os.environ.get("EHS_UPDATE_API") or app_env().get("EHS_UPDATE_API") or API   # mirrors / GitHub Enterprise
        url = f"{api.rstrip('/')}/repos/{repo}/tarball/{urllib.parse.quote(sha)}"
        download(url, tgz, run)
        run.log(f"downloaded {os.path.getsize(tgz) / 1e6:.1f} MB")
        run.phase("extract", "Unpacking safely")
        shutil.rmtree(dest, ignore_errors=True)
        safe_extract(tgz, dest)
        os.remove(tgz)
        for must in ("manage.py", "easyhotspot/settings.py", "install.sh", "requirements.txt"):
            if not os.path.exists(os.path.join(dest, must)):
                raise Fail(f"this does not look like EasyHotSpot: {must} is missing")
        run.phase("syntax", "Checking the new code compiles")
        py = os.path.join(APP, "venv", "bin", "python")
        sh([py if os.path.exists(py) else sys.executable, "-m", "compileall", "-q", "-x", r"(^|/)(tests|simulator/tests)/",
            dest], run)
        ch = changes(dest)
        run.st["changes"] = ch
        write_json(os.path.join(dest, ".ehs-stage.json"), {"sha": sha, "repo": repo, "ok": True, "changes": ch,
                                                           "staged": datetime.datetime.now().isoformat()})
        run.log(f"new migrations: {len(ch['migrations'])}, packages changed: {ch['requirements']}, "
                f"firewall/agent code changed: {bool(ch['engine'])}")
        run.done("staged")
        return dest
    except Exception as e:
        run.done("failed", str(e))
        raise


# ======================================================================= install
def snapshot(run, tag):
    os.makedirs(SNAP, exist_ok=True)
    os.chmod(SNAP, 0o700)
    code = os.path.join(SNAP, f"{tag}.code.tar.gz")
    with tarfile.open(code, "w:gz") as t:
        t.add(APP, arcname="app", filter=lambda ti: None if any(
            seg in ("venv", "__pycache__", ".git") for seg in ti.name.split("/")) else ti)
    run.log(f"code snapshot {os.path.getsize(code) / 1e6:.1f} MB")
    db = dump_db(run, os.path.join(SNAP, f"{tag}.db"))
    snaps = sorted((f for f in os.listdir(SNAP) if f.endswith(".code.tar.gz")),
                   key=lambda f: os.path.getmtime(os.path.join(SNAP, f)))
    for old in snaps[:-KEEP_SNAPSHOTS]:
        base = old[:-len(".code.tar.gz")]
        for ext in (".code.tar.gz", ".db"):
            try:
                os.remove(os.path.join(SNAP, base + ext))
            except OSError:
                pass
    return {"code": code, "db": db}


def _db():
    url = app_env().get("EHS_DATABASE_URL", "")
    return urllib.parse.urlparse(url) if url else None


def dump_db(run, path):
    u = _db()
    if not u:
        return None
    if u.scheme.startswith("postgres"):
        env = dict(os.environ, PGPASSWORD=urllib.parse.unquote(u.password or ""))
        sh(["pg_dump", "-Fc", "-h", u.hostname or "127.0.0.1", "-p", str(u.port or 5432), "-U",
            urllib.parse.unquote(u.username or "ehs"), "-f", path, u.path.lstrip("/")], run, env=env)
    elif u.scheme.startswith("sqlite"):
        shutil.copy2(u.path, path)
    else:
        return None
    run.log(f"database snapshot {os.path.getsize(path) / 1e6:.1f} MB")
    return path


def restore_db(run, path):
    u = _db()
    if not (u and path and os.path.exists(path)):
        return
    if u.scheme.startswith("postgres"):
        env = dict(os.environ, PGPASSWORD=urllib.parse.unquote(u.password or ""))
        sh(["pg_restore", "--clean", "--if-exists", "--no-owner", "-h", u.hostname or "127.0.0.1", "-p",
            str(u.port or 5432), "-U", urllib.parse.unquote(u.username or "ehs"), "-d", u.path.lstrip("/"), path],
           run, env=env, check=False)
    elif u.scheme.startswith("sqlite"):
        shutil.copy2(path, u.path)


def services(enabled_only=True):
    out = []
    for s in SERVICES:
        rc, _ = sh(["systemctl", "is-enabled", s], check=False)
        if rc == 0 or not enabled_only:
            out.append(s)
    return out


def sync_code(src, run):
    excl = []
    for e in EXCLUDE:
        excl += ["--exclude", e]
    sh(["rsync", "-a", "--delete"] + excl + ["--exclude", ".ehs-stage.json", src.rstrip("/") + "/", APP + "/"], run)
    sh(["chown", "-R", "root:root", APP], run, check=False)


def nginx_conf(run):
    """New web-server settings ship with the code too (kept: this box's portal name).  Tested before use."""
    src = os.path.join(APP, "packaging", "nginx", "easyhotspot.conf")
    dst = "/etc/nginx/sites-available/easyhotspot.conf"
    if not (os.path.exists(src) and os.path.exists(dst)):
        return
    cur = open(dst).read()
    m = re.search(r"return 302 http://([^/]+)/portal/", cur)
    new = open(src).read().replace("__PORTAL_HOST__", m.group(1) if m else "login.hotspot")
    if new == cur:
        return
    with open(dst, "w") as f:
        f.write(new)
    if subprocess.run(["nginx", "-t"], capture_output=True).returncode != 0:
        with open(dst, "w") as f:
            f.write(cur)
        run.log("new nginx settings did not pass `nginx -t` — kept the old ones")
        return
    subprocess.run(["systemctl", "reload", "nginx"], capture_output=True)
    run.log("nginx settings updated")


def apt_packages(run):
    """Install system packages a new feature needs (packaging/apt-packages.txt).  Never fatal: an offline box
    keeps running and the feature says what is missing."""
    lst = os.path.join(APP, "packaging", "apt-packages.txt")
    if not os.path.exists(lst):
        return
    want = [l.strip() for l in open(lst) if l.strip() and not l.startswith("#")]
    missing = []
    for pkg in want:
        out = subprocess.run(["dpkg-query", "-W", "-f=${Status}", pkg], capture_output=True, text=True).stdout
        if "install ok installed" not in out:
            missing.append(pkg)
    if not missing:
        return
    run.phase("apt", "Installing system packages: " + ", ".join(missing))
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    for cmd in (["apt-get", "update", "-q"], ["apt-get", "install", "-y", "-q", "--no-install-recommends"] + missing):
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=env)
        if p.returncode != 0:
            run.log(f"could not install {', '.join(missing)} (offline?): {(p.stderr or '')[-300:]}")
            return
    if "cups" in missing and not os.path.exists("/etc/easyhotspot/print-enabled"):
        for u in ("cups.path", "cups.socket", "cups", "cups-browsed"):
            subprocess.run(["systemctl", "disable", "--now", u], capture_output=True)


def post_sync(ch, run):
    py = os.path.join(APP, "venv", "bin")
    if ch.get("requirements"):
        run.phase("packages", "Installing Python packages")
        sh([os.path.join(py, "pip"), "install", "-q", "-r", os.path.join(APP, "requirements.txt")], run, timeout=1800)
    apt_packages(run)
    run.phase("system", "Updating commands and system services")
    for sub in ("packaging", "simulator", "agent", "install.sh"):          # scripts stay executable
        top = os.path.join(APP, sub)
        walk = [(top, [], [""])] if os.path.isfile(top) else os.walk(top)
        for d, _, files in walk:
            for fn in files:
                fp = os.path.join(d, fn) if fn else d
                if not os.path.islink(fp) and _is_script(fp):
                    os.chmod(fp, 0o755)
    sh(["install", "-m", "0755", os.path.join(APP, "packaging", "ehs-wrapper.sh"), "/usr/local/bin/ehs"], run, check=False)
    with open("/usr/local/bin/ehs-sim", "w") as f:
        f.write(f'#!/bin/sh\nPYTHONPATH={APP}/simulator exec {APP}/venv/bin/python -m ehs_sim "$@"\n')
    os.chmod("/usr/local/bin/ehs-sim", 0o755)
    nginx_conf(run)
    backend = os.path.join(APP, "packaging", "cups", "ehs-backend")
    if os.path.exists(backend) and os.path.isdir("/usr/lib/cups/backend"):
        shutil.copyfile(backend, "/usr/lib/cups/backend/ehs")
        os.chmod("/usr/lib/cups/backend/ehs", 0o700)
    os.makedirs("/var/spool/ehs-print/release", mode=0o700, exist_ok=True)
    units = os.path.join(APP, "packaging", "systemd")
    if os.path.isdir(units):
        for fn in os.listdir(units):
            if fn.startswith("ehs-") and fn.endswith(".service"):
                shutil.copy2(os.path.join(units, fn), os.path.join("/etc/systemd/system", fn))
        sh(["systemctl", "daemon-reload"], run, check=False)
        sh(["systemctl", "enable", "ehs-update-verify.service"], run, check=False)
    for svc in wanted_services(run):            # e.g. ehs-radius once the MikroTik controller is on
        sh(["systemctl", "enable", svc], run, check=False)
    git_hooks(run)


def wanted_services(run):
    """Optional services the enabled modules need (asked from the app; empty if it can't answer yet)."""
    rc, out = django(["ehs_wanted_services"], run, check=False, timeout=120)
    return [ln.strip() for ln in out.splitlines() if rc == 0 and ln.strip() in SERVICES]


HOOK = """#!/bin/sh
# EasyHotSpot: finish {what} — service files, packages, migrations, restart, self-test.
{guard}if [ "$(id -u)" = "0" ]; then
  /usr/local/bin/ehs refresh || echo "EasyHotSpot: refresh failed — see the lines above"
else
  echo "EasyHotSpot: now run as root:  ehs refresh"
fi
"""
LAST_PATCH = ('d="$(git rev-parse --git-dir)/rebase-apply"\n'
              '[ -f "$d/next" ] && [ -f "$d/last" ] && [ "$(cat "$d/next")" != "$(cat "$d/last")" ] && exit 0\n')


def git_hooks(run):
    """A box kept up to date with git gets the same finishing steps as an in-app update, by itself."""
    hooks = os.path.join(APP, ".git", "hooks")
    if not os.path.isdir(hooks):
        return
    for name, what, guard in (("post-merge", "a `git pull`", ""),
                              ("post-applypatch", "a `git am` (after its last patch)", LAST_PATCH)):
        path = os.path.join(hooks, name)
        body = HOOK.format(what=what, guard=guard)
        try:
            with open(path) as f:
                if f.read() == body:
                    continue
        except OSError:
            pass
        with open(path, "w") as f:
            f.write(body)
        os.chmod(path, 0o755)
        run.log(f"git hook installed: {name}")


def migrate(run):
    run.phase("migrate", "Applying database migrations")
    django(["migrate", "--noinput"], run)
    run.phase("static", "Collecting static files")
    django(["collectstatic", "--noinput", "-v0"], run, check=False)


def restart(run, svcs):
    run.phase("restart", "Restarting EasyHotSpot")
    if "ehs-agent" in svcs:
        sh(["systemctl", "restart", "ehs-agent"], run)
        wait(lambda: agent_ping(), 60, "agent did not come back")
    rest = [s for s in svcs if s != "ehs-agent"]
    if rest:
        sh(["systemctl", "restart"] + rest, run)


def agent_ping():
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(5)
        s.connect(AGENT_SOCK)
        s.sendall(b'{"cmd": "ping", "args": {}}\n')
        buf = b""
        while not buf.endswith(b"\n"):
            c = s.recv(4096)
            if not c:
                break
            buf += c
        s.close()
        return json.loads(buf or b"{}").get("ok") is True
    except (OSError, ValueError):
        return False


def wait(fn, secs, why):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(2)
    raise Fail(why)


def http_ok(url, host=None, want=(200, 301, 302)):
    req = urllib.request.Request(url, headers={"Host": host} if host else {})

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req, timeout=15) as r:
            return r.status in want, r.read(4000)
    except urllib.error.HTTPError as e:
        return e.code in want, b""
    except OSError:
        return False, b""


def selftest(run, svcs, apply_needed=False, expect_sha=None):
    """The checks that decide whether an update stays."""
    run.phase("selftest", "Self-test: services, agent, web, portal, firewall, database")
    for s in svcs:
        wait(lambda s=s: sh(["systemctl", "is-active", "--quiet", s], check=False)[0] == 0, 90, f"{s} is not running")
    run.log("services running: " + ", ".join(svcs))
    wait(agent_ping, 60, "the agent does not answer")
    run.log("agent answers")

    def web():
        ok, body = http_ok("http://127.0.0.1/healthz")
        return ok and b'"ok": true' in body
    wait(web, 120, "the web interface does not answer /healthz")
    run.log("web interface healthy")
    if "ehs-radius" in svcs:                    # MikroTik customers log in through it
        wait(lambda: django(["ehs_radius_check", "--service"], None, check=False, timeout=60)[0] == 0, 60,
             "the RADIUS service for MikroTik hotspots does not answer")
        run.log("RADIUS service answers (MikroTik logins)")
        django(["ehs_radius_check"], run, check=False, timeout=60)      # the full picture, for the log
    # migrations again: anything a restart, a late worker or a reboot left pending is applied now
    rc, out = django(["migrate", "--check", "--noinput"], run, check=False)
    if rc != 0:
        run.log("pending migrations found after restart — applying them")
        django(["migrate", "--noinput"], run)
        rc, _ = django(["migrate", "--check", "--noinput"], run, check=False)
        if rc != 0:
            raise Fail("migrations still pending")
    django(["check"], run)
    if apply_needed:
        run.phase("apply", "Applying the network configuration with the new code")
        sh(["/usr/local/bin/ehs", "apply", "--no-safe"], run, timeout=900)
    run.phase("verify", "Checking customers are served")
    wait(lambda: http_ok("http://127.0.0.1/portal/")[0], 90, "the captive portal does not answer")
    run.log("captive portal answers")
    rc, out = sh(["nft", "list", "table", "inet", "ehs"], check=False)
    if rc != 0 and was_applied():
        raise Fail("the firewall (nft table inet ehs) is missing")
    if sh(["systemctl", "is-enabled", "--quiet", "dnsmasq"], check=False)[0] == 0:
        wait(lambda: sh(["systemctl", "is-active", "--quiet", "dnsmasq"], check=False)[0] == 0, 60,
             "DHCP/DNS (dnsmasq) is not running")
        run.log("DHCP/DNS running")
    if expect_sha:
        cur = installed().get("sha")
        if cur != expect_sha:
            raise Fail(f"installed version is {cur}, expected {expect_sha}")


def was_applied():
    return os.path.exists("/etc/easyhotspot/current") or os.path.exists("/var/lib/easyhotspot/agent-state.json")


def write_release(sha, repo, info=None):
    rel = {"sha": sha, "repo": repo, "installed_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    rel.update(info or {})
    write_json(os.path.join(APP, "RELEASE.json"), rel, mode=0o644)


def install(sha, reboot=False, trigger="manual", repo=None):
    cur = installed()
    run = Run("install", sha, from_sha=cur.get("sha"), trigger=trigger, reboot=reboot)
    snap = None
    synced = migrated = False
    svcs = services()
    try:
        src = os.path.join(STAGING, sha)
        meta = read_json(os.path.join(src, ".ehs-stage.json"))
        if not (meta and meta.get("ok")):
            if not repo:
                raise Fail("this version is not downloaded yet")
            run.phase("stage", "Downloading the update first")
            stage(repo, sha, Run("stage", sha, repo=repo))
            meta = read_json(os.path.join(src, ".ehs-stage.json"))
            run.save()
        repo = repo or meta.get("repo")
        ch = changes(src)
        run.st["changes"] = ch
        run.phase("preflight", "Preflight: disk space and a Django check of the new code")
        free = shutil.disk_usage(APP).free
        if free < 400e6:
            raise Fail(f"only {free / 1e6:.0f} MB free on disk")
        if ch["requirements"]:
            run.log("new Python packages: installing them before the check (additive, safe to keep)")
            sh([os.path.join(APP, "venv", "bin", "pip"), "install", "-q", "-r", os.path.join(src, "requirements.txt")],
               run, timeout=1800)
        rc, out = sh(["runuser", "-u", "ehs", "--", os.path.join(APP, "venv", "bin", "python"), "manage.py", "check"],
                     run, check=False, env=app_env(), cwd=src) if os.geteuid() == 0 else (0, "")
        if rc != 0:
            raise Fail("the new version fails Django's own check — nothing was changed")
        run.phase("snapshot", "Snapshot of the current code and database (for rollback)")
        snap = snapshot(run, (cur.get("sha") or "unknown")[:12] + datetime.datetime.now().strftime("-%Y%m%d%H%M%S"))
        run.st["snapshot"] = snap
        run.save()
        open(os.path.join(UPD, "updating"), "w").close()
        run.phase("sync", "Installing the new code")
        sync_code(src, run)
        synced = True
        write_release(sha, repo, {"from": cur.get("sha"), "trigger": trigger})
        post_sync(ch, run)
        migrate(run)
        migrated = True
        if reboot:
            run.phase("reboot", "Rebooting to finish (the self-test runs after start-up)")
            write_json(PENDING, {"sha": sha, "from": cur.get("sha"), "snapshot": snap, "svcs": svcs,
                                 "apply": ch["needs_apply"], "log": run.log_path, "migrated": True})
            run.st["state"] = "rebooting"
            run.end_phase(True)
            run.save()
            sh(["systemctl", "reboot"], run, check=False)
            return
        restart(run, services())                  # includes services this update just enabled
        selftest(run, services(), apply_needed=ch["needs_apply"], expect_sha=sha)
        _cleanup_ok(sha)
        run.done("done")
    except Exception as e:
        err = str(e)
        run.log(f"!! {err}")
        run.end_phase(False, err)                 # the step that failed shows as failed
        if synced:
            _rollback(run, snap, svcs, migrated, err)
        else:
            run.done("failed", err)
        _clear_updating()
        raise SystemExit(1)
    _clear_updating()


def refresh():
    """Finish an update made by hand (git pull / git am / copied files): everything an in-app update does
    after copying the code, without the snapshot — the code is already in place."""
    import hashlib
    head = ""
    if os.path.isdir(os.path.join(APP, ".git")):
        head = sh(["git", "-C", APP, "rev-parse", "HEAD"], check=False)[1].strip()
    run = Run("refresh", head or installed().get("sha"), trigger="hand")
    try:
        req = os.path.join(APP, "requirements.txt")
        mark = os.path.join(UPD, "requirements.sha256")
        digest = hashlib.sha256(open(req, "rb").read()).hexdigest() if os.path.exists(req) else ""
        old = open(mark).read().strip() if os.path.exists(mark) else ""
        post_sync({"requirements": digest != old}, run)
        if digest:
            with open(mark, "w") as f:
                f.write(digest)
        migrate(run)
        restart(run, services())
        selftest(run, services())
        if head:
            write_release(head, installed().get("repo") or "local", {"trigger": "hand"})
        run.done("done")
        print("\nEasyHotSpot is up to date and running.")
        return 0
    except Exception as e:
        run.log(f"!! {e}")
        run.done("failed", str(e))
        print(f"\nRefresh failed: {e}\nFull log: {run.log_path}", file=sys.stderr)
        return 1


def _cleanup_ok(sha):
    shutil.rmtree(os.path.join(STAGING, sha), ignore_errors=True)


def _clear_updating():
    try:
        os.remove(os.path.join(UPD, "updating"))
    except OSError:
        pass


def _rollback(run, snap, svcs, migrated, why):
    run.phase("rollback", "Rolling back to the previous version")
    try:
        if not snap:
            raise Fail("no snapshot")
        for s in [x for x in DB_USERS if x in svcs]:
            sh(["systemctl", "stop", s], run, check=False)
        tmp = os.path.join(UPD, "restore")
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        with tarfile.open(snap["code"], "r:gz") as t:
            t.extractall(tmp, **({"filter": "fully_trusted"} if hasattr(tarfile, "data_filter") else {}))
        sync_code(os.path.join(tmp, "app"), run)
        rel = os.path.join(tmp, "app", "RELEASE.json")
        if os.path.exists(rel):
            shutil.copy2(rel, os.path.join(APP, "RELEASE.json"))
        else:
            try:
                os.remove(os.path.join(APP, "RELEASE.json"))
            except OSError:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
        if migrated and snap.get("db"):
            run.log("restoring the database as it was before the update")
            restore_db(run, snap["db"])
        units = os.path.join(APP, "packaging", "systemd")
        for fn in os.listdir(units):
            if fn.startswith("ehs-") and fn.endswith(".service"):
                shutil.copy2(os.path.join(units, fn), os.path.join("/etc/systemd/system", fn))
        sh(["systemctl", "daemon-reload"], run, check=False)
        restart(run, svcs)
        try:
            selftest(run, svcs, apply_needed=True)
            run.done("rolled_back", f"update failed and was rolled back: {why}")
        except Exception as e2:
            run.done("rolled_back", f"update failed ({why}); rolled back, but the old version also reports: {e2}")
    except Exception as e:
        run.done("failed", f"update failed ({why}) and the rollback failed too: {e}. "
                           f"Snapshot: {snap}. Run `ehs-updater rollback` or restore a backup.")


def verify(pending=False):
    p = read_json(PENDING) if pending else None
    if pending and not p:
        return 0
    run = Run("verify", (p or {}).get("sha") or installed().get("sha"), from_sha=(p or {}).get("from"))
    if p:
        try:
            os.remove(PENDING)
        except OSError:
            pass
    try:
        selftest(run, services(), apply_needed=bool((p or {}).get("apply")), expect_sha=(p or {}).get("sha"))
        if p:
            _cleanup_ok(p["sha"])
        run.done("done")
        return 0
    except Exception as e:
        run.end_phase(False, str(e))
        if p:
            _rollback(run, p.get("snapshot"), p.get("svcs") or services(), p.get("migrated"), str(e))
        else:
            run.done("failed", str(e))
        return 1
    finally:
        _clear_updating()


def rollback(to=None):
    snaps = sorted((f for f in os.listdir(SNAP) if f.endswith(".code.tar.gz")),
                   key=lambda f: os.path.getmtime(os.path.join(SNAP, f))) if os.path.isdir(SNAP) else []
    if to:
        snaps = [f for f in snaps if f.startswith(to[:12])]
    if not snaps:
        raise SystemExit("no snapshot to roll back to")
    base = os.path.join(SNAP, snaps[-1][:-len(".code.tar.gz")])
    snap = {"code": base + ".code.tar.gz", "db": base + ".db" if os.path.exists(base + ".db") else None}
    run = Run("rollback", installed().get("sha"))
    _rollback(run, snap, services(), True, "requested by an administrator")
    return 0 if run.st["state"] == "rolled_back" else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ehs-updater")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stage")
    s.add_argument("--repo", required=True)
    s.add_argument("--sha", required=True)
    i = sub.add_parser("install")
    i.add_argument("--sha", required=True)
    i.add_argument("--repo")
    i.add_argument("--reboot", action="store_true")
    i.add_argument("--trigger", default="manual")
    v = sub.add_parser("verify")
    v.add_argument("--pending", action="store_true")
    r = sub.add_parser("rollback")
    r.add_argument("--to")
    sub.add_parser("refresh")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(read_json(STATUS, {}), indent=1))
        return 0
    if os.geteuid() != 0:
        raise SystemExit("ehs-updater must run as root")
    fd = lock()
    try:
        if a.cmd == "stage":
            stage(a.repo, a.sha)
        elif a.cmd == "install":
            install(a.sha, reboot=a.reboot, trigger=a.trigger, repo=a.repo)
        elif a.cmd == "verify":
            return verify(pending=a.pending)
        elif a.cmd == "rollback":
            return rollback(a.to)
        elif a.cmd == "refresh":
            return refresh()
    except Fail as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
