#!/usr/bin/env python3
"""
EasyHotSpot updater — runs as root, standard library only, outside the code it replaces.

    ehs-updater.py stage   --repo OWNER/NAME --sha SHA        download + verify into a root-only folder
                                                              (OWNER/NAME must be the box's update source:
                                                              engine/update_source.py)
    ehs-updater.py install --sha SHA [--reboot] [--trigger T]  backup, install, migrate, restart, self-test
    ehs-updater.py verify  [--pending]                        self-test (after a reboot: finish the update)
    ehs-updater.py rollback [--to SHA]                        go back to the code + database before an update
    ehs-updater.py refresh                                    finish a hand update (git pull / git am): service
                                                              files, packages, migrations, restart, self-test
    ehs-updater.py status                                     print the status as JSON

The web app (user `ehs`) never writes code that root runs: it asks the agent, the agent copies this
script to /run and starts it with systemd-run, and this script downloads the exact commit (by SHA)
from GitHub over HTTPS into /var/lib/easyhotspot-updates/staging — a folder only root can write.

Downloading fetches only what changed: GitHub lists every file of the new commit with its git hash, files this box
already has (same hash) are copied from the installed code, and only the others are downloaded — one small file
at a time, each checked against its git hash, kept when the line drops, so a slow or breaking line only ever
repeats the file it was on.  The whole archive is the fallback when the file list can't be had.

Install = preflight (syntax + Django check of the new code) → snapshot of code and database → sync
code → Python packages → systemd units → migrations → static files → restart (services, or a full
reboot) → self-test (services, agent, web, portal, firewall) → migrations again if any are pending →
done.  Any failure after the snapshot rolls code and database back and restarts the old version.
"""
import argparse
import datetime
import fcntl
import fnmatch
import gzip
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import ssl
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
SERVICES = ["ehs-agent", "ehs-web", "ehs-worker", "ehs-worker-fast", "ehs-beat", "ehs-rosapi", "ehs-secd",
            "ehs-ai-worker", "ehs-radius", "ehs-honeypot", "ehs-nvr", "ehs-team", "ehs-iot", "ehs-fleet", "ehs-proxy", "ehs-cdn", "ehs-share", "ehs-line", "ehs-scribe"]
DB_USERS = ["ehs-web", "ehs-worker", "ehs-worker-fast", "ehs-beat", "ehs-rosapi", "ehs-secd", "ehs-ai-worker",
            "ehs-radius", "ehs-honeypot", "ehs-nvr", "ehs-team", "ehs-iot", "ehs-fleet", "ehs-proxy", "ehs-cdn", "ehs-share", "ehs-line", "ehs-scribe"]
# rest while an update works: the heavy background jobs (accounting, sign-ins and the web pages go on)
REST = ["ehs-ai-worker", "ehs-worker"]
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


def _born(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


class Run:
    """Status + log of one operation, written as it goes so the web page can follow it."""

    def __init__(self, action, sha=None, **extra):
        os.makedirs(LOGS, exist_ok=True)
        now = datetime.datetime.now(datetime.timezone.utc)
        self.log_path = os.path.join(LOGS, f"{now:%Y%m%d-%H%M%S}-{action}-{(sha or 'x')[:10]}.log")
        self.st = {"action": action, "state": "running", "sha": sha, "phase": "", "phases": [],
                   "started": now.isoformat(), "finished": None, "error": "", "log": self.log_path,
                   "pid": os.getpid(), "pid_start": _born(os.getpid())}       # engine/update_state.py: is it still alive?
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
    say = (run.log if run else print)
    try:
        target, with_token = _final_url(url)
    except Exception as e:                         # can't resolve: let the normal request follow redirects
        say(f"could not resolve the download address ({e}); using it as is")
        target, with_token = url, True
    last_note = 0.0
    resumable = False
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
                    mode, resumable = "ab", True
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
                raise Fail(f"GitHub answered {e.code} for the download — the box tries again at its next check")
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
            again = ("It continues where it stopped when you try again." if resumable else
                     "This server can't continue a broken download, so try again when the line is better.")
            raise Fail(f"download failed {attempts} times — the internet line is too unstable right now ({err}). {again}")
        wait = min(10 * attempt, 60)
        have = os.path.getsize(dest) if os.path.exists(dest) else 0
        say(f"try {attempt}/{attempts} stopped at {have / 1e6:.2f} MB: {err} — again in {wait} s")
        time.sleep(wait)


# ----------------------------------------------------------------------- only what changed
GIT_FILE_MODES = ("100644", "100755", "120000")


class NoFileList(Exception):
    """GitHub can't give the commit's file list (private without token, mirror, too big): use the archive."""


def _size(n):
    return f"{n / 1e3:.0f} KB" if n < 100_000 else f"{n / 1e6:.2f} MB"


def blob_sha(data):
    """The hash git gives a file's content — what GitHub lists for every file of a commit."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _api_base():
    return (os.environ.get("EHS_UPDATE_API") or app_env().get("EHS_UPDATE_API") or API).rstrip("/")   # mirrors / GHE


def _raw_base(api):
    raw = os.environ.get("EHS_UPDATE_RAW") or app_env().get("EHS_UPDATE_RAW")
    if raw:
        return raw.rstrip("/")
    return "https://raw.githubusercontent.com" if api == "https://api.github.com" else None


def _get_json(url, timeout=60):
    req = urllib.request.Request(url, headers={**_headers(), "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
        if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
            data = gzip.decompress(data)
    return json.loads(data)


class Fetcher:
    """Many small files over one kept-alive HTTPS connection per host (a new TLS handshake for every file costs
    seconds on a slow line); goes through the system's proxy like urllib does."""

    def __init__(self, timeout=60):
        self.timeout, self.conns = timeout, {}
        self.ctx = ssl.create_default_context()

    def _conn(self, scheme, host, port):
        key = (scheme, host, port)
        c = self.conns.get(key)
        if c is None:
            proxy = urllib.request.getproxies().get(scheme)
            if proxy and not urllib.request.proxy_bypass(host):
                pu = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
                if scheme == "https":
                    c = http.client.HTTPSConnection(pu.hostname, pu.port or 3128, timeout=self.timeout, context=self.ctx)
                else:
                    c = http.client.HTTPConnection(pu.hostname, pu.port or 3128, timeout=self.timeout)
                c.set_tunnel(host, port)
            elif scheme == "https":
                c = http.client.HTTPSConnection(host, port, timeout=self.timeout, context=self.ctx)
            else:
                c = http.client.HTTPConnection(host, port, timeout=self.timeout)
            self.conns[key] = c
        return key, c

    def get(self, url, headers):
        """(status, body). A dropped or stale connection is opened again once; the second failure is raised."""
        for _hop in range(4):                                  # follow a few redirects
            u = urllib.parse.urlsplit(url)
            port = u.port or (443 if u.scheme == "https" else 80)
            for again in (False, True):
                key, c = self._conn(u.scheme, u.hostname, port)
                try:
                    c.request("GET", (u.path or "/") + (f"?{u.query}" if u.query else ""),
                              headers={**headers, "Host": u.netloc, "Connection": "keep-alive"})
                    r = c.getresponse()
                    body = r.read()
                    break
                except (http.client.HTTPException, OSError):
                    c.close()
                    self.conns.pop(key, None)
                    if again:
                        raise
            if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                url = urllib.parse.urljoin(url, r.getheader("Location"))
                headers = {k: v for k, v in headers.items() if k.lower() != "authorization"}   # never to another host
                continue
            if (r.getheader("Content-Length") or "").isdigit() and len(body) < int(r.getheader("Content-Length")):
                raise http.client.IncompleteRead(body, int(r.getheader("Content-Length")) - len(body))
            return r.status, body
        raise http.client.HTTPException("too many redirects")

    def close(self):
        for c in self.conns.values():
            try:
                c.close()
            except OSError:
                pass
        self.conns.clear()


def file_list(repo, sha, api, run, attempts=6):
    """Every file of the commit: path, git hash, mode, size — one small request (sent compressed)."""
    url = f"{api}/repos/{repo}/git/trees/{urllib.parse.quote(sha)}?recursive=1"
    err = ""
    for attempt in range(1, attempts + 1):
        try:
            data = _get_json(url)
            break
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404, 409, 422):
                raise NoFileList(f"GitHub answered {e.code} for the file list")
            err = f"HTTP {e.code}"
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            if isinstance(e, urllib.error.URLError) and (isinstance(e.reason, FileNotFoundError) or
                                                         str(e.reason).startswith("unknown url type")):
                raise NoFileList("this update source has no file list")
            err = f"{e.__class__.__name__}: {e}"
        if attempt == attempts:
            raise Fail(f"could not get the list of files ({err}) — the internet line is too unstable right now")
        wait = min(10 * attempt, 60)
        run.log(f"file list: try {attempt}/{attempts} failed ({err}) — again in {wait} s")
        time.sleep(wait)
    if data.get("truncated"):
        raise NoFileList("the commit has too many files for one list")
    out = []
    for e in data.get("tree") or []:
        if e.get("type") != "blob" or e.get("mode") not in GIT_FILE_MODES:
            continue                                         # folders, submodules
        path = e.get("path") or ""
        if path.startswith("/") or "\\" in path or any(p in ("", ".", "..") for p in path.split("/")):
            raise Fail(f"unsafe path in the file list: {path}")
        if not re.fullmatch(r"[0-9a-f]{40}", e.get("sha") or ""):
            raise Fail(f"bad file hash in the file list: {path}")
        out.append({"path": path, "sha": e["sha"], "mode": e["mode"], "size": int(e.get("size") or 0)})
    if not out:
        raise NoFileList("the file list is empty")
    return out


def _crlf_rules(text):
    """The repository's .gitattributes, as far as line endings go: [(pattern, wants CRLF)]. GitHub's archive
    applies them (Windows .bat files get CRLF); a file fetched alone is the stored content (LF), so the updater
    applies them itself — the staged tree is the same either way."""
    rules = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        pat, *attrs = line.split()
        if "eol=crlf" in attrs:
            rules.append((pat, True))
        elif "eol=lf" in attrs or "-text" in attrs or "binary" in attrs:
            rules.append((pat, False))
    return rules


def _wants_crlf(path, rules):
    want = False
    for pat, crlf in rules:                                  # later lines win, as in git
        p = pat.lstrip("/")
        target = path if "/" in pat.strip("/") else path.rsplit("/", 1)[-1]
        if fnmatch.fnmatchcase(target, p):
            want = crlf
    return want


def _to_crlf(data):
    return re.sub(rb"(?<!\r)\n", b"\r\n", data)


def _local_blob(path, mode, crlf=False):
    """The git hash of the installed copy of a file, or None."""
    fp = os.path.join(APP, path)
    try:
        if mode == "120000":
            return blob_sha(os.readlink(fp).encode()) if os.path.islink(fp) else None
        if os.path.islink(fp) or not os.path.isfile(fp):
            return None
        with open(fp, "rb") as f:
            data = f.read()
        return blob_sha(data.replace(b"\r\n", b"\n") if crlf else data)
    except OSError:
        return None


def fetch_changed(repo, sha, dest, run, api):
    """Build the staged tree of `sha` from the installed code plus only the files that changed.
    Raises NoFileList when the archive must be used instead; Fail when the line keeps breaking (what arrived is
    kept: the next try continues with the next file)."""
    entries = file_list(repo, sha, api, run)
    parts = os.path.join(STAGING, f"{sha}.parts")
    os.makedirs(parts, exist_ok=True)

    def cached(e):
        fp = os.path.join(parts, e["sha"])
        try:
            with open(fp, "rb") as f:
                return blob_sha(f.read()) == e["sha"]
        except OSError:
            return False
    rules = []
    attrs = next((e for e in entries if e["path"] == ".gitattributes"), None)
    if attrs:
        if _local_blob(".gitattributes", attrs["mode"]) == attrs["sha"]:
            text = open(os.path.join(APP, ".gitattributes"), "rb").read()
        elif cached(attrs):
            text = open(os.path.join(parts, attrs["sha"]), "rb").read()
        else:
            text = b""                                       # fetched below with the rest; rules read after
        rules = _crlf_rules(text.decode("utf-8", "replace"))
    crlf = {e["path"]: e["mode"] != "120000" and _wants_crlf(e["path"], rules) for e in entries}
    local = {e["path"]: _local_blob(e["path"], e["mode"], crlf[e["path"]]) == e["sha"] for e in entries}
    need = [e for e in entries if not local[e["path"]] and not cached(e)]
    need.sort(key=lambda e: e["path"] != ".gitattributes")   # first: it says how the others are written
    total = sum(e["size"] for e in need)
    reused = sum(1 for e in entries if local[e["path"]])
    run.log(f"{len(entries) - reused} of {len(entries)} files are new or changed ({_size(total)} to download"
            f"{'' if len(need) == len(entries) - reused else f', {len(entries) - reused - len(need)} already here from a try before'})"
            f" — {reused} files are the same as on this box")
    raw = _raw_base(api)
    fetcher = Fetcher()
    got, last_note = 0, time.monotonic()
    try:
        for k, e in enumerate(need, 1):
            data = _fetch_one(fetcher, repo, sha, e, api, raw, run)
            tmp = os.path.join(parts, e["sha"] + ".tmp")
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, os.path.join(parts, e["sha"]))
            got += len(data)
            now = time.monotonic()
            if now - last_note > 15 or k == len(need):
                last_note = now
                run.log(f"… {k} of {len(need)} files · {_size(got)} of {_size(total)}")
    finally:
        fetcher.close()

    if attrs and not rules and not local[".gitattributes"]:
        rules = _crlf_rules(open(os.path.join(parts, attrs["sha"]), "rb").read().decode("utf-8", "replace"))
        crlf = {e["path"]: e["mode"] != "120000" and _wants_crlf(e["path"], rules) for e in entries}

    run.phase("extract", "Putting the new version together")
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    root = os.path.realpath(dest)
    for e in entries:
        target = os.path.join(root, e["path"])
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if local[e["path"]]:
            src = os.path.join(APP, e["path"])
            data = os.readlink(src).encode() if e["mode"] == "120000" else open(src, "rb").read()
            if crlf[e["path"]]:
                data = data.replace(b"\r\n", b"\n")
        else:
            with open(os.path.join(parts, e["sha"]), "rb") as f:
                data = f.read()
        if blob_sha(data) != e["sha"]:                        # the installed copy changed under us
            raise Fail(f"{e['path']} changed while the update was put together — try again")
        if e["mode"] == "120000":
            link = os.path.realpath(os.path.join(os.path.dirname(target), data.decode()))
            if not link.startswith(root + os.sep):
                raise Fail(f"unsafe link in the update: {e['path']}")
            os.symlink(data.decode(), target)
        else:
            with open(target, "wb") as f:
                f.write(_to_crlf(data) if crlf[e["path"]] else data)
    _normal_perms(root)
    shutil.rmtree(parts, ignore_errors=True)
    run.log(f"every file checked against its git hash ({len(entries)} files)")
    return dest


def _fetch_one(fetcher, repo, sha, e, api, raw, run, attempts=8):
    """One file, retried with growing pauses; accepted only when its content has the listed git hash."""
    urls = []
    if raw:
        urls.append((f"{raw}/{repo}/{urllib.parse.quote(sha)}/{urllib.parse.quote(e['path'])}", False))
    urls.append((f"{api}/repos/{repo}/git/blobs/{e['sha']}", True))
    tok = _headers().get("Authorization")
    err = ""
    for attempt in range(1, attempts + 1):
        for url, is_api in urls:
            headers = {"User-Agent": "EasyHotSpot-Updater"}
            if is_api:
                headers["Accept"] = "application/vnd.github.raw"
            if tok:
                headers["Authorization"] = tok
            try:
                status, body = fetcher.get(url, headers)
            except (http.client.HTTPException, OSError) as ex:
                err = f"connection broke off ({ex.__class__.__name__})"
                continue                                     # the other address, then wait and retry
            if status == 200 and blob_sha(body) == e["sha"]:
                return body
            if status == 200:
                err = "it arrived damaged"
                break
            if status in (401, 403) and is_api:
                raise Fail(f"GitHub refused {e['path']} (HTTP {status}) — GitHub's limit for this internet address; "
                           "the files that arrived are kept and the next try continues")
            err = f"HTTP {status}"                           # e.g. 404 on the raw address: try the API one
        if attempt == attempts:
            raise Fail(f"{e['path']} could not be downloaded ({err}) after {attempts} tries — the internet line is "
                       "too unstable right now. The files that arrived are kept: the next try continues from here.")
        wait = min(5 * attempt, 60)
        run.log(f"{e['path']}: try {attempt}/{attempts} — {err} — again in {wait} s")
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
    _normal_perms(root)


def _normal_perms(root):
    """Predictable permissions whatever the source says: dirs 755, files 644, scripts 755.
    Scripts are recognised by their "#!" line, not by mode bits: a repository uploaded from Windows loses the
    executable bits, and dnsmasq refuses a dhcp-script that is not executable."""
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


CDN_RELEASES = os.environ.get("EHS_CDN_RELEASES", "/var/lib/easyhotspot/cdn-release")
TAPTAP = os.environ.get("EHS_TAPTAP_URL", "https://taptapnetwork.com").rstrip("/")


def cdn_archive(sha, run):
    """The release archive the TapTap CDN brought from a box nearby (apps/cdn on the box) — used instead of GitHub
    only when it is byte for byte the archive TapTap fingerprinted at GitHub. The web app merely hands the bytes over:
    they are copied here first (root only, no link followed), and the copy is checked against the fingerprint asked
    from TapTap here, over HTTPS. → the path of the checked copy, or None (then GitHub, as always)."""
    src = os.path.join(CDN_RELEASES, f"{sha}.tar.gz")
    if len(sha) != 40 or not os.path.isfile(src):
        return None
    try:
        req = urllib.request.Request(f"{TAPTAP}/api/cdn/v1/release/{sha}", headers={"User-Agent": "EasyHotSpot-updater"})
        with urllib.request.urlopen(req, timeout=20) as r:
            fp = json.loads(r.read() or b"{}")
    except (OSError, ValueError, urllib.error.URLError) as e:
        run.log(f"TapTap CDN: no fingerprint for this version ({getattr(e, 'reason', e)}) — from GitHub")
        return None
    dest = os.path.join(STAGING, f"{sha}.tar.gz")
    h, size = hashlib.sha256(), 0
    try:
        fd = os.open(src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f, open(dest, "wb") as out:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
                size += len(block)
                out.write(block)
    except OSError as e:
        run.log(f"TapTap CDN: the archive could not be read ({e}) — from GitHub")
        return None
    if fp.get("sha256") != h.hexdigest() or fp.get("size") != size or not str(fp.get("sha", "")).startswith(sha):
        os.remove(dest)
        run.log("TapTap CDN: the archive here is not the one TapTap fingerprinted — ignored, from GitHub")
        return None
    return dest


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
        for old in os.listdir(STAGING):               # keep one staged release (and what arrived of it)
            if old not in (sha, f"{sha}.tar.gz", f"{sha}.parts"):
                p = os.path.join(STAGING, old)
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        run.phase("download", f"Downloading version {sha[:10]}")
        api = _api_base()
        local = cdn_archive(sha, run)
        if local:
            run.log(f"from the TapTap CDN: {os.path.getsize(local) / 1e6:.1f} MB from a box nearby, byte for byte the "
                    "archive TapTap fingerprinted at GitHub")
            run.phase("extract", "Unpacking safely")
            shutil.rmtree(dest, ignore_errors=True)
            safe_extract(local, dest)
            os.remove(local)
        try:
            if not local:
                fetch_changed(repo, sha, dest, run, api)
        except NoFileList as e:
            run.log(f"{e} — downloading the whole archive instead")
            tgz = os.path.join(STAGING, f"{sha}.tar.gz")
            url = f"{api}/repos/{repo}/tarball/{urllib.parse.quote(sha)}"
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


def snapshot_tables(path):
    """The tables a pg_dump snapshot holds, as "schema.table"."""
    rc, out = sh(["pg_restore", "-l", path], check=False)
    if rc != 0:
        return None
    return {f"{m.group(1)}.{m.group(2)}" for m in re.finditer(r"^\d+; \d+ \d+ TABLE (\S+) (\S+) ", out, re.M)}


def restore_db(run, path):
    u = _db()
    if not (u and path and os.path.exists(path)):
        return
    if u.scheme.startswith("postgres"):
        env = dict(os.environ, PGPASSWORD=urllib.parse.unquote(u.password or ""))
        who = ["-h", u.hostname or "127.0.0.1", "-p", str(u.port or 5432), "-U",
               urllib.parse.unquote(u.username or "ehs"), "-d", u.path.lstrip("/")]
        # `pg_restore --clean` replaces only the tables the snapshot has. Tables the rolled-back update created would
        # stay behind while django_migrations forgets them, and the next install fails: relation "…" already exists
        # (found in the field, 14 Dec 2026). They also block dropping the tables they point to. So they go first.
        keep = snapshot_tables(path)
        rc, now = sh(["psql", "-AtX"] + who + ["-c", "SELECT schemaname || '.' || tablename FROM pg_tables "
                      "WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"], env=env, check=False)
        if keep is not None and rc == 0:
            extra = sorted(t for t in now.split() if "." in t and t not in keep)
            if extra:
                run.log("tables the update had added, removed with it: " + ", ".join(t.split(".", 1)[1] for t in extra))
                sql = "DROP TABLE IF EXISTS " + ", ".join(
                    ".".join('"' + part.replace('"', '""') + '"' for part in t.split(".", 1)) for t in extra) + " CASCADE"
                sh(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1"] + who + ["-c", sql], run, env=env, check=False)
        else:
            run.log("could not compare the tables with the snapshot; restoring what it has")
        sh(["pg_restore", "--clean", "--if-exists", "--no-owner"] + who[:-2] + ["-d", u.path.lstrip("/"), path],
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
    # only what is not root's yet, and not the Python packages: writing every owner again took minutes on a slow disk
    sh(["find", APP, "-path", os.path.join(APP, "venv"), "-prune", "-o", "(", "!", "-uid", "0", "-o", "!", "-gid", "0", ")",
        "-exec", "chown", "-h", "root:root", "{}", "+"], run, check=False)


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


# Keep the files that are already there, never stop to ask. EHS Talk writes the call server's own files
# (/etc/asterisk/pjsip.conf …) before the asterisk package arrives; dpkg then asks "keep yours or take the package's?",
# nobody answers in an unattended run, and the install fails ("end of file on stdin at conffile prompt") — found in
# the field, logged only as "dpkg returned an error code (1)". The half-installed package then blocked every later try.
DPKG_KEEP = ["--force-confdef", "--force-confold"]
APT_KEEP = ["-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"]
OFFLINE = re.compile(r"Could not resolve|Temporary failure resolving|Failed to fetch|Network is unreachable|"
                     r"Connection timed out|Could not connect|No route to host", re.I)
APT_WHY = re.compile(r"dpkg: error|end of file on stdin|conffile prompt|Errors were encountered|^E: |Unable to locate|"
                     r"no installation candidate|Failed to fetch|Could not resolve|Temporary failure|Job for .* failed|"
                     r"returned error exit status|dpkg was interrupted|Could not get lock|held broken packages")


def apt_reason(p):
    """The lines of an apt/dpkg run that say why it failed (dpkg writes them to stdout, apt only sums up on stderr)."""
    lines = [l.strip() for l in ((p.stdout or "") + "\n" + (p.stderr or "")).splitlines() if l.strip()]
    why = list(dict.fromkeys(l for l in lines if APT_WHY.search(l)))
    return (" · ".join(why) or " · ".join(lines[-3:]))[-700:]


def apt_packages(run):
    """Install system packages a new feature needs.  Never fatal: an offline box keeps running and the feature says
    what is missing.  With the package engine (packaging/ehs-pkg.py) every package gets every way it can come — and
    what still fails goes to TapTap with the next check-in, for a hotfix; without it (a release from before), the
    plain list in packaging/apt-packages.txt."""
    engine = os.path.join(APP, "packaging", "ehs-pkg.py")
    if os.path.exists(engine):
        run.phase("apt", "Checking system packages")
        p = subprocess.run(["/usr/bin/python3", "-I", engine, "install", "--run", "updater"], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=4 * 3600)
        for line in (p.stdout or "").splitlines():
            if line.startswith("==>"):
                run.log("  " + line[4:])
        if p.returncode in (10, 20):
            run.log("some packages did not install — TapTap gets the list with the next check-in "
                    "(`python3 /opt/easyhotspot/packaging/ehs-pkg.py status`)")
        elif p.returncode not in (0,):
            run.log(f"package engine ended with code {p.returncode}: {(p.stderr or '').strip()[-300:]}")
        if not os.path.exists("/etc/easyhotspot/print-enabled"):
            for u in ("cups.path", "cups.socket", "cups", "cups-browsed"):
                subprocess.run(["systemctl", "disable", "--now", u], capture_output=True)
        return
    lst = os.path.join(APP, "packaging", "apt-packages.txt")
    if not os.path.exists(lst):
        return
    want = [l.strip() for l in open(lst) if l.strip() and not l.startswith("#")]
    missing = []
    for pkg in want:
        out = subprocess.run(["dpkg-query", "-W", "-f=${Status}", pkg], capture_output=True, text=True).stdout
        if "install ok installed" not in out:          # not there, or stuck half-way ("unpacked", "half-configured")
            missing.append(pkg)
    if not missing:
        return
    run.phase("apt", "Installing system packages: " + ", ".join(missing))
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")

    def apt(cmd):
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=1800, env=env)
    # first finish what an earlier run left half-way (keeping the box's own files), or nothing can be installed
    p = apt(["dpkg"] + DPKG_KEEP + ["--configure", "-a"])
    if p.returncode != 0:
        run.log(f"finishing an earlier package install that stopped half-way: {apt_reason(p)}")
    for cmd in (["apt-get", "update", "-q"],
                ["apt-get", "install", "-y", "-q", "--no-install-recommends"] + APT_KEEP + missing):
        p = apt(cmd)
        if p.returncode != 0:
            text = (p.stdout or "") + (p.stderr or "")
            why = "offline?" if OFFLINE.search(text) else "the package manager refused"
            run.log(f"could not install {', '.join(missing)} ({why}): {apt_reason(p)}")
            return
    run.log(f"installed {', '.join(missing)}")
    if "cups" in missing and not os.path.exists("/etc/easyhotspot/print-enabled"):
        for u in ("cups.path", "cups.socket", "cups", "cups-browsed"):
            subprocess.run(["systemctl", "disable", "--now", u], capture_output=True)


GUARD_DROPIN = "/etc/systemd/system/dnsmasq.service.d/95-easyhotspot.conf"
OLD_DROPIN = "/etc/systemd/system/dnsmasq.service.d/80-easyhotspot-guard.conf"
GUARD_SRC = os.path.join(APP, "packaging", "systemd", "dnsmasq-easyhotspot.conf")


def _guard_text():
    try:
        with open(GUARD_SRC) as f:
            return f.read()
    except OSError:
        return ""


GUARD_TEXT = _guard_text() or ("[Service]\nExecStartPre=-/bin/bash /opt/easyhotspot/packaging/dnsmasq-guard.sh\n")


def dnsmasq_guard(run):
    """dnsmasq that can't stay down: the guard before every start, dnsmasq in the foreground (no PID file to wait
    for — it sat "activating"), always restarted. A box where it is down or stuck gets it back now."""
    if not os.path.exists(os.path.join(APP, "packaging", "dnsmasq-guard.sh")):
        return
    text = _guard_text() or GUARD_TEXT
    os.makedirs(os.path.dirname(GUARD_DROPIN), exist_ok=True)
    os.makedirs("/var/lib/easyhotspot/dns", exist_ok=True)
    try:
        with open(GUARD_DROPIN) as f:
            same = f.read() == text
    except OSError:
        same = False
    changed = not same or os.path.exists(OLD_DROPIN)
    if changed:
        with open(GUARD_DROPIN, "w") as f:
            f.write(text)
        if os.path.exists(OLD_DROPIN):
            os.remove(OLD_DROPIN)
        sh(["systemctl", "daemon-reload"], run, check=False)
    enabled = sh(["systemctl", "is-enabled", "--quiet", "dnsmasq"], check=False)[0] == 0
    state = (sh(["systemctl", "is-active", "dnsmasq"], check=False)[1] or "").strip()
    if enabled and (changed or state != "active"):     # the new way of running takes effect now; stuck → free it
        sh(["systemctl", "reset-failed", "dnsmasq"], run, check=False)
        sh(["systemctl", "restart", "--no-block", "dnsmasq"], run, check=False, timeout=60)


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
    dnsmasq_guard(run)
    units = os.path.join(APP, "packaging", "systemd")
    if os.path.isdir(units):
        for fn in os.listdir(units):
            if fn.startswith("ehs-") and fn.endswith(".service"):
                shutil.copy2(os.path.join(units, fn), os.path.join("/etc/systemd/system", fn))
        sh(["systemctl", "daemon-reload"], run, check=False)
        sh(["systemctl", "enable", "ehs-update-verify.service"], run, check=False)
        if os.path.exists(os.path.join(units, "ehs-discover.service")):   # EHS Connect finds the box
            sh(["systemctl", "enable", "ehs-discover.service"], run, check=False)
            sh(["systemctl", "restart", "ehs-discover.service"], run, check=False)
        # Net Guard (network & service self-repair): on every box; started now unless NetworkManager still runs
        # the network (a box installed before the handover — it starts with the next boot then)
        if os.path.exists(os.path.join(units, "ehs-netguard.service")):
            sh(["systemctl", "enable", "ehs-netguard.service"], run, check=False)
            nm = subprocess.run(["systemctl", "is-active", "NetworkManager"], capture_output=True, text=True)
            if nm.stdout.strip() != "active":
                sh(["systemctl", "restart", "ehs-netguard.service"], run, check=False)
    # Appliance mode: a box that should show only the EasyHotSpot console and does not yet (installed before this
    # existed, or brought up to date by hand) becomes one — its desktop goes now, or at the next start if someone is
    # using it. `ehs desktop restore` (or installing with --keep-desktop) says no for good.
    takeover = os.path.join(APP, "packaging", "ehs-takeover.sh")
    if os.path.exists(takeover):
        sh(["/bin/bash", takeover, "ensure"], run, check=False, timeout=600)
    for svc in wanted_services(run):            # e.g. ehs-radius once the MikroTik controller is on
        sh(["systemctl", "enable", svc], run, check=False)
    git_hooks(run)


def wanted_services(run):
    """Optional services the enabled modules need (asked from the app; empty if it can't answer yet)."""
    # Only a hint: services already enabled stay enabled, so a slow or stuck answer (a busy database during the
    # update) must never fail — and roll back — a whole update.
    try:
        rc, out = django(["ehs_wanted_services"], run, check=False, timeout=45)
    except subprocess.TimeoutExpired:
        if run:
            run.log("  (no answer in 45 s about optional services — keeping the ones already enabled)")
        return []
    except Exception as e:                      # noqa: BLE001 — same reasoning
        if run:
            run.log(f"  (could not ask about optional services: {e} — keeping the ones already enabled)")
        return []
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


def stop(run, svcs, secs=60):
    """Stop services together. Whoever has not ended after a while is ended: one after the other, a busy box needed 90
    seconds for each (nine minutes, 28 Dec 2026)."""
    if not svcs:
        return
    try:
        sh(["systemctl", "stop"] + svcs, run, check=False, timeout=secs)
    except subprocess.TimeoutExpired:
        run.log(f"  (still running after {secs} s: ended)")
        sh(["systemctl", "kill", "-s", "SIGKILL"] + svcs, run, check=False, timeout=60)
        try:
            sh(["systemctl", "stop"] + svcs, run, check=False, timeout=60)
        except subprocess.TimeoutExpired:
            pass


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
    resting = []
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
        resting = [s for s in REST if s in svcs]
        stop(run, resting)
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
            if resting:                           # they rested for an update that did not come
                sh(["systemctl", "start"] + resting, run, check=False)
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


def refresh_apart():
    """`ehs refresh` typed by a person, or started by git: as a system job of its own. It restarts the website and the agent, and the
    terminal it was typed in may live inside one of them, or close on a bad line; then the updater died in the middle.
    Returns the exit code, or None when it has to run right here (no systemd, or it is a job of its own already)."""
    try:
        with open("/proc/self/cgroup") as f:
            if "ehs-update-" in f.read():
                return None
    except OSError:
        return None
    if not os.path.isdir("/run/systemd/system") or not shutil.which("systemd-run"):
        return None
    before = read_json(STATUS, {}).get("started")
    dst, unit = "/run/ehs-updater.py", f"ehs-update-refresh-{int(time.time())}"
    shutil.copy2(os.path.abspath(__file__), dst)
    os.chmod(dst, 0o700)
    rc, out = sh(["systemd-run", "--collect", "--no-block", f"--unit={unit}", "--property=TimeoutStopSec=1800",
                  "/usr/bin/python3", dst, "refresh"], check=False)
    if rc != 0:
        print(f"(runs in this terminal: {out.strip()[-200:]})", flush=True)
        return None
    print("The update runs by itself: you may close this terminal. To see it again:  ehs update log", flush=True)
    seen, gone, end = 0, 0, time.monotonic() + 3600
    while time.monotonic() < end:
        st = read_json(STATUS, {}) or {}
        mine = st.get("started") != before and st.get("action") == "refresh"
        if mine:
            try:
                with open(st["log"], errors="replace") as f:
                    lines = f.readlines()
            except OSError:
                lines = []
            for ln in lines[seen:]:
                print(ln.rstrip(), flush=True)
            seen = len(lines)
            if st.get("state") != "running":
                return 0 if st["state"] == "done" else 1
        # the job ended and left no result: look twice, it may just have written it
        gone = 0 if sh(["systemctl", "is-active", "--quiet", unit], check=False)[0] == 0 else gone + 1
        if gone > 4:
            print(f"The updater stopped without a result. See:  journalctl -u {unit}", file=sys.stderr)
            return 1
        time.sleep(1)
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
        stop(run, [x for x in DB_USERS if x in svcs])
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


def update_source():
    """The box's one update source: engine/update_source.py of the installed code, with root's ehs.env (a developer's
    EHS_UPDATE_*).  The agent checks this already; the updater checks again — it is what downloads code root runs."""
    import importlib.util
    path = os.path.join(APP, "engine", "update_source.py")
    try:
        spec = importlib.util.spec_from_file_location("ehs_update_source", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except (OSError, ImportError, SyntaxError, AttributeError):
        return None, None                      # a box older than the locked source: the agent's check stands
    return mod, mod.source(app_env())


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
    if a.cmd in ("stage", "install") and getattr(a, "repo", None):
        mod, src = update_source()
        if mod and not mod.same_repo(a.repo, src["repo"]):
            print("error: updates only come from this box's own update source", file=sys.stderr)
            return 2
    signal.signal(signal.SIGHUP, signal.SIG_IGN)           # a closed terminal does not stop an update half way
    if a.cmd == "refresh":
        os.close(lock())                                   # busy? say so here, not in a log
        rc = refresh_apart()
        if rc is not None:
            return rc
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
