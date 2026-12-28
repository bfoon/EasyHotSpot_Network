#!/usr/bin/python3 -I
"""
EasyHotSpot package engine — /opt/easyhotspot/packaging/ehs-pkg.py (run as root; standard library only, so it works
before the app's own Python exists).

    ehs-pkg.py repos   [--force]                 make apt able to install: components, backports, broken sources,
                                                 a mirror that died, a clock that is wrong, a half-finished dpkg
    ehs-pkg.py install [--tier core|feature|all] [--only PKG ...] [--retry-failed] [--run NAME] [--no-recipes]
    ehs-pkg.py status  [--json]                  what failed, why, what TapTap sent
    ehs-pkg.py hotfix  FILE [--aid EHS-…]        a hotfix TapTap signed: check the signature, apply, retry
    ehs-pkg.py lifeline [--once]                 a box whose install could not finish talks to TapTap by itself
    ehs-pkg.py lifeline-on | lifeline-off
    ehs-pkg.py skip PKG | unskip PKG
    ehs-pkg.py recipe-done PKG RC                (called by a recipe when it ends)

Nothing here stops an install over one package. Every package is tried every way it can be:

    1. the release's own archive (after fixing what stops apt: dpkg left half-way, a lock, a dead mirror, a clock
       in the past, a third-party repository that broke `apt-get update`)
    2. other names for it (manifest alt=, or an alias TapTap sent)
    3. <codename>-backports (manifest "backports", or TapTap asked for it)
    4. a .deb TapTap pointed to (https, checked against its sha256)
    5. a recipe that builds it (packaging/recipes/<name>.sh, in the background)

What still fails is written to /var/lib/easyhotspot/pkg-report.json. The box's TapTap check-in carries it (or, when
the install could not even finish, the lifeline timer does), TapTap support — or TapTap's playbook — answers with a
hotfix, and this file applies it.

A hotfix is never a shell script. It is a list of declared operations (add a repository with its pinned key, enable
backports, use another package name, install a checked .deb, run a recipe shipped with EasyHotSpot, preseed answers,
switch off a broken source, retry, re-run the installer), signed with TapTap's Ed25519 hotfix key that the box pinned.
"""
import argparse
import base64
import datetime
import fcntl
import glob
import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
MANIFEST = os.path.join(HERE, "packages.manifest")
RECIPES = os.path.join(HERE, "recipes")
STATE = os.environ.get("EHS_DATA_DIR", "/var/lib/easyhotspot")
REPORT = os.path.join(STATE, "pkg-report.json")
ETC = "/etc/easyhotspot"
APTDIR = os.path.join(ETC, "apt")                      # what hotfixes left: aliases, skips, debs, sources
PUBKEY = os.path.join(ETC, "taptap-hotfix.pub")        # TapTap's hotfix key (hex), pinned
LIFELINE_TOKEN = os.path.join(ETC, "lifeline.token")
LOGDIR = "/var/log/easyhotspot"
LOG = os.path.join(LOGDIR, "pkg.log")
LOCK = "/run/ehs-pkg.lock"
DEBCACHE = "/var/cache/easyhotspot/debs"
UPDATE_STAMP = "/var/lib/easyhotspot/.apt-updated"
TAPTAP = (os.environ.get("EHS_TAPTAP_URL") or "https://taptapnetwork.com").rstrip("/")

PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{0,80}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,40}$")
FPR_RE = re.compile(r"^[0-9A-F]{40}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
SUITE_RE = re.compile(r"^[a-z0-9][a-z0-9.\-/]{0,60}$")
COMP_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{0,40}$")
URI_RE = re.compile(r"^https://[A-Za-z0-9.\-]{1,200}(:\d{1,5})?(/[A-Za-z0-9._~%/+\-]*)?$")
DEBCONF_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{0,80} [A-Za-z0-9_./\-]{1,120} (boolean|string|select|note|multiselect)"
                        r" [^\n\r]{0,300}$")
SOURCE_FILE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,100}\.(list|sources)$")
OPS = {"apt_source", "components", "backports", "pin", "alias", "deb", "recipe", "debconf", "disable_source",
       "retry", "rerun_install", "skip", "unskip", "mirror"}
SPKI_ED25519 = bytes.fromhex("302a300506032b6570032100")

APT_OPTS = ["-y", "-q", "--no-install-recommends",
            "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold",
            "-o", "DPkg::Lock::Timeout=600", "-o", "Acquire::Retries=3", "-o", "APT::Get::Fix-Missing=true"]
ENV = dict(os.environ, DEBIAN_FRONTEND="noninteractive", NEEDRESTART_MODE="a", NEEDRESTART_SUSPEND="1",
           APT_LISTCHANGES_FRONTEND="none", LC_ALL="C.UTF-8", LANG="C.UTF-8")

OFFLINE = re.compile(r"Could not resolve|Temporary failure resolving|Network is unreachable|Connection timed out|"
                     r"Could not connect|No route to host|Connection refused", re.I)
REASONS = [                                            # (reason, pattern) — first match wins
    ("no_candidate", re.compile(r"has no installation candidate|Unable to locate package|"
                                r"no longer available|is not available", re.I)),
    ("conffile", re.compile(r"conffile prompt|end of file on stdin", re.I)),
    ("held", re.compile(r"held broken packages|held packages", re.I)),
    ("dependency", re.compile(r"Depends:|unmet dependencies|dependency problems|but it is not (going to be )?"
                              r"installable|Conflicts:|Breaks:", re.I)),
    ("lock", re.compile(r"Could not get lock|Unable to acquire the dpkg frontend lock", re.I)),
    ("dpkg_interrupted", re.compile(r"dpkg was interrupted", re.I)),
    ("disk_full", re.compile(r"No space left on device|You don't have enough free space", re.I)),
    ("hash_mismatch", re.compile(r"Hash Sum mismatch|File has unexpected size", re.I)),
    ("service_failed", re.compile(r"Job for .* failed|subprocess installed post-installation script returned", re.I)),
    ("offline", OFFLINE),
    ("dpkg_error", re.compile(r"dpkg: error|Sub-process /usr/bin/dpkg returned an error", re.I)),
]
WHY = re.compile(r"^E: |dpkg: error|unrecoverable fatal error|statoverride|Depends:|has no installation candidate|Unable to locate|conffile|"
                 r"Failed to fetch|NO_PUBKEY|not signed|Release file|is not valid yet|held|Job for|returned error",
                 re.I)


# ───────────────────────────────────────────────────────── small helpers
def now():
    return int(time.time())


def iso(t=None):
    return datetime.datetime.fromtimestamp(t or time.time(), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def say(msg, color="32"):
    line = f"[{iso()}] {msg}"
    try:
        os.makedirs(LOGDIR, exist_ok=True)
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass
    if sys.stdout.isatty():
        print(f"\033[{color}m==>\033[0m {msg}", flush=True)
    else:
        print(f"==> {msg}", flush=True)


def warn(msg):
    say(msg, "33")


def run(cmd, timeout=3600, input_text=None):
    """(returncode, stdout+stderr)."""
    try:
        p = subprocess.run(cmd, input=input_text, stdin=None if input_text is not None else subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=timeout, env=ENV)
        return p.returncode, (p.stdout or "") + "\n" + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout} s: {' '.join(cmd)[:200]}"
    except OSError as e:
        return 127, str(e)


def why(text, n=6):
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    hits = list(dict.fromkeys(l for l in lines if WHY.search(l)))
    return (" · ".join(hits[-n:]) or " · ".join(lines[-3:]))[-900:]


def classify(text):
    for reason, rx in REASONS:
        if rx.search(text or ""):
            return reason
    return "unknown"


def write_json(path, data, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    try:                                                # the web app (user ehs) reads the report
        import grp
        os.chown(path, 0, grp.getgrnam("ehs").gr_gid)
    except (KeyError, OSError, ImportError):
        pass


def read_json(path, default):
    try:
        with open(path) as f:
            v = json.load(f)
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def os_info():
    d = {}
    try:
        for line in open("/etc/os-release"):
            k, _, v = line.strip().partition("=")
            d[k] = v.strip().strip('"')
    except OSError:
        pass
    code = d.get("VERSION_CODENAME") or d.get("UBUNTU_CODENAME") or ""
    if not code and d.get("ID") == "debian":
        code = {"11": "bullseye", "12": "bookworm", "13": "trixie", "14": "forky"}.get(d.get("VERSION_ID", ""), "")
    rc, arch = run(["dpkg", "--print-architecture"], timeout=10)
    like = (d.get("ID_LIKE") or "").split()
    family = d.get("ID") if d.get("ID") in ("debian", "ubuntu") else ("ubuntu" if "ubuntu" in like else
                                                                      "debian" if "debian" in like else d.get("ID", ""))
    return {"id": d.get("ID", ""), "family": family, "version": d.get("VERSION_ID", ""), "codename": code,
            "name": d.get("PRETTY_NAME", ""), "arch": arch.strip().splitlines()[0] if rc == 0 and arch.strip() else ""}


class Lock:
    def __enter__(self):
        self.f = open(LOCK, "w")
        for _ in range(720):                            # another run (updater, hotfix) finishes first: up to 1 h
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                time.sleep(5)
        raise SystemExit("another package run has held the lock for an hour")

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


# ───────────────────────────────────────────────────────── report
def report():
    r = read_json(REPORT, {})
    r.setdefault("v", 1)
    r.setdefault("packages", {})
    r.setdefault("repos", {"changes": [], "disabled": [], "errors": []})
    r.setdefault("hotfixes", {})
    return r


def save_report(r):
    r["at"] = iso()
    pk = r.get("packages", {})
    r["failed"] = sorted(p for p, v in pk.items() if v.get("state") == "failed")
    r["core_failed"] = sorted(p for p, v in pk.items() if v.get("state") == "failed" and v.get("tier") == "core")
    r["building"] = sorted(p for p, v in pk.items() if v.get("state") == "building")
    r["ok"] = not r["failed"] and not r["building"]
    r["repos"]["changes"] = r["repos"].get("changes", [])[-40:]
    r["repos"]["errors"] = r["repos"].get("errors", [])[-20:]
    hf = r.get("hotfixes", {})
    if len(hf) > 60:                                    # keep the newest 60
        for k in sorted(hf, key=lambda k: hf[k].get("at", ""))[:-60]:
            hf.pop(k, None)
    write_json(REPORT, r)


def note_pkg(r, pkg, state, tier="feature", **extra):
    old = r["packages"].get(pkg, {})
    e = {"state": state, "tier": tier, "at": iso(), "tries": int(old.get("tries", 0)) + (1 if state == "failed" else 0)}
    e.update({k: v for k, v in extra.items() if v not in (None, "")})
    if state in ("installed",) and not e.get("via"):
        r["packages"].pop(pkg, None)                    # a plain install: nothing worth reporting
        return
    r["packages"][pkg] = e


def repo_change(r, text):
    r["repos"].setdefault("changes", []).append({"at": iso(), "what": text[:300]})
    say(text)


# ───────────────────────────────────────────────────────── manifest
def manifest(path=MANIFEST):
    out = []
    if not os.path.exists(path):
        return out
    for raw in open(path):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        bits = line.split()
        if len(bits) < 2 or bits[0] not in ("core", "feature") or not PKG_RE.match(bits[1]):
            continue
        e = {"tier": bits[0], "pkg": bits[1], "alts": [], "backports": False, "recipe": "", "module": "", "only": ""}
        for o in bits[2:]:
            k, _, v = o.partition("=")
            if k == "alt":
                e["alts"] = [a for a in v.split("|") if PKG_RE.match(a)]
            elif k == "backports":
                e["backports"] = True
            elif k == "recipe" and NAME_RE.match(v):
                e["recipe"] = v
            elif k in ("module", "only"):
                e[k] = v
        out.append(e)
    return out


def hotfix_conf():
    return {"aliases": read_json(os.path.join(APTDIR, "aliases.json"), {}),
            "skip": read_json(os.path.join(APTDIR, "skip.json"), []),
            "backports": read_json(os.path.join(APTDIR, "backports.json"), []),
            "debs": read_json(os.path.join(APTDIR, "debs.json"), {}),
            "recipes": read_json(os.path.join(APTDIR, "recipes.json"), [])}


def save_conf(name, value):
    os.makedirs(APTDIR, mode=0o755, exist_ok=True)
    write_json(os.path.join(APTDIR, name), value)


# ───────────────────────────────────────────────────────── dpkg / apt state
def is_installed(pkg):
    rc, out = run(["dpkg-query", "-W", "-f=${Status}", pkg], timeout=20)
    return rc == 0 and "install ok installed" in out


def heal_statoverride(r=None):
    """dpkg stops everything ("unknown system user … in statoverride file") when a user or group named in a
    permission override was removed (a package purged before its override was): such an override goes."""
    import grp
    import pwd
    try:
        lines = open("/var/lib/dpkg/statoverride").read().splitlines()
    except OSError:
        return
    for line in lines:
        bits = line.split(None, 3)
        if len(bits) != 4:
            continue
        user, group, _, path = bits
        try:
            if not user.startswith("#"):
                pwd.getpwnam(user)
            if not group.startswith("#"):
                grp.getgrnam(group)
        except KeyError:
            if user == "root" or group == "root":
                continue                                # a system without root in passwd is beyond this file
            rc, out = run(["dpkg-statoverride", "--remove", path], timeout=30)
            if r is not None and rc == 0:
                repo_change(r, f"removed dpkg's permission override for {path} ({user}:{group} no longer exists)")


def heal_dpkg(r=None):
    """Finish what an earlier run left half-way (keeping the box's own config files), then let apt fix the rest."""
    try:
        if POLICY_MARK in open(POLICY_RC).read():         # left by a run that was killed: services may start again
            os.remove(POLICY_RC)
    except OSError:
        pass
    heal_statoverride(r)
    rc, out = run(["dpkg", "--force-confdef", "--force-confold", "--configure", "-a"], timeout=1800)
    if rc != 0:
        warn(f"dpkg had unfinished work that did not finish cleanly: {why(out, 3)}")
    rc, out = run(["apt-get"] + APT_OPTS + ["-f", "install"], timeout=1800)
    if rc != 0:
        warn(f"apt could not repair broken dependencies by itself: {why(out, 3)}")
        if r is not None:
            r["repos"]["errors"].append({"at": iso(), "what": "apt -f install: " + why(out, 3)})


def madison(pkg):
    """[(version, suite)] apt knows for pkg."""
    rc, out = run(["apt-cache", "madison", pkg], timeout=60)
    res = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 3 and parts[0] == pkg:
            toks = parts[2].split()                     # "<uri> <suite>/<component> <arch> Packages"
            res.append((parts[1], toks[1].split("/")[0] if len(toks) > 1 else ""))
    return res


def has_candidate(pkg):
    rc, out = run(["apt-cache", "policy", pkg], timeout=60)
    m = re.search(r"Candidate:\s*(\S+)", out)
    return bool(m and m.group(1) != "(none)")


# ───────────────────────────────────────────────────────── repositories
DEB_COMPS = ["main", "contrib", "non-free", "non-free-firmware"]
UBU_COMPS = ["main", "restricted", "universe", "multiverse"]
DEB_KEYRING = "/usr/share/keyrings/debian-archive-keyring.gpg"
UBU_KEYRING = "/usr/share/keyrings/ubuntu-archive-keyring.gpg"


def _comps(osi):
    if osi["family"] == "ubuntu":
        return UBU_COMPS
    comps = list(DEB_COMPS)
    if osi["codename"] in ("buster", "bullseye"):
        comps.remove("non-free-firmware")
    return comps


def _distro_suite(osi, suite):
    c = osi["codename"]
    return bool(c) and (suite == c or suite.startswith(c + "-") or suite.startswith(c + "/"))


def _source_files():
    files = ["/etc/apt/sources.list"] + sorted(glob.glob("/etc/apt/sources.list.d/*.list")) + \
        sorted(glob.glob("/etc/apt/sources.list.d/*.sources"))
    return [f for f in files if os.path.isfile(f)]


def _backup(path):
    bk = os.path.join(STATE, "apt-backup")
    os.makedirs(bk, mode=0o700, exist_ok=True)
    dst = os.path.join(bk, os.path.basename(path) + "." + time.strftime("%Y%m%d%H%M%S"))
    if os.path.exists(path) and not os.path.exists(dst):
        shutil.copy2(path, dst)


def fix_sources(r, osi):
    """cdrom entries off; every distribution source offers the components EasyHotSpot needs."""
    want = _comps(osi)
    have_distro = False
    for path in _source_files():
        try:
            text = open(path).read()
        except OSError:
            continue
        new = text
        if path.endswith(".list"):
            lines = []
            for line in text.splitlines():
                s = line.strip()
                if re.match(r"^deb(-src)?\s+(\[[^\]]*\]\s+)?cdrom:", s):
                    lines.append("# " + line + "   # off: EasyHotSpot (installation disc)")
                    continue
                m = re.match(r"^(deb)\s+(\[[^\]]*\]\s+)?(\S+)\s+(\S+)\s+(.*)$", s)
                if m and _distro_suite(osi, m.group(4)):
                    have_distro = True
                    comps = m.group(5).split()
                    add = [c for c in want if c not in comps]
                    if add:
                        line = line.rstrip() + " " + " ".join(add)
                lines.append(line)
            new = "\n".join(lines) + ("\n" if text.endswith("\n") or not text else "")
        else:
            blocks, out = re.split(r"\n\s*\n", text), []
            for b in blocks:
                if re.search(r"^URIs:\s*cdrom:", b, re.M | re.I) and not re.search(r"^Enabled:\s*no", b, re.M | re.I):
                    b = b.rstrip() + "\nEnabled: no"
                suites = re.search(r"^Suites:\s*(.+)$", b, re.M)
                if suites and any(_distro_suite(osi, s) for s in suites.group(1).split()) \
                        and not re.search(r"^Enabled:\s*no", b, re.M | re.I):
                    have_distro = True
                    m = re.search(r"^Components:\s*(.*)$", b, re.M)
                    if m:
                        comps = m.group(1).split()
                        add = [c for c in want if c not in comps]
                        if add:
                            b = b[:m.end()] + " " + " ".join(add) + b[m.end():]
                out.append(b)
            new = "\n\n".join(out)
        if new != text:
            _backup(path)
            with open(path, "w") as f:
                f.write(new)
            repo_change(r, f"{path}: installation disc off / components {' '.join(want)} on")
    if not have_distro and osi["codename"]:
        _write_distro_sources(r, osi)


def _write_distro_sources(r, osi):
    c = osi["codename"]
    path = "/etc/apt/sources.list.d/ehs-distro.sources"
    if osi["family"] == "ubuntu":
        arch_ports = osi["arch"] not in ("amd64", "i386")
        uri = "http://ports.ubuntu.com/ubuntu-ports" if arch_ports else "http://archive.ubuntu.com/ubuntu"
        sec = "http://ports.ubuntu.com/ubuntu-ports" if arch_ports else "http://security.ubuntu.com/ubuntu"
        body = (f"Types: deb\nURIs: {uri}\nSuites: {c} {c}-updates {c}-backports\nComponents: {' '.join(UBU_COMPS)}\n"
                f"Signed-By: {UBU_KEYRING}\n\nTypes: deb\nURIs: {sec}\nSuites: {c}-security\n"
                f"Components: {' '.join(UBU_COMPS)}\nSigned-By: {UBU_KEYRING}\n")
    else:
        comps = " ".join(_comps(osi))
        body = (f"Types: deb\nURIs: http://deb.debian.org/debian\nSuites: {c} {c}-updates\nComponents: {comps}\n"
                f"Signed-By: {DEB_KEYRING}\n\nTypes: deb\nURIs: http://security.debian.org/debian-security\n"
                f"Suites: {c}-security\nComponents: {comps}\nSigned-By: {DEB_KEYRING}\n")
    with open(path, "w") as f:
        f.write(body)
    repo_change(r, f"no {osi['family']} archive was configured: added {path}")


def ensure_backports(r, osi):
    if not osi["codename"]:
        return
    c = osi["codename"]
    for path in _source_files():
        try:
            t = open(path).read()
        except OSError:
            continue
        if re.search(rf"(^deb\s.*\s{c}-backports\s)|(^Suites:.*\b{c}-backports\b)", t, re.M):
            return
    path = "/etc/apt/sources.list.d/ehs-backports.sources"
    if osi["family"] == "ubuntu":
        uri = "http://archive.ubuntu.com/ubuntu" if osi["arch"] in ("amd64", "i386") else \
            "http://ports.ubuntu.com/ubuntu-ports"
        body = (f"Types: deb\nURIs: {uri}\nSuites: {c}-backports\nComponents: {' '.join(UBU_COMPS)}\n"
                f"Signed-By: {UBU_KEYRING}\n")
    else:
        body = (f"Types: deb\nURIs: http://deb.debian.org/debian\nSuites: {c}-backports\n"
                f"Components: {' '.join(_comps(osi))}\nSigned-By: {DEB_KEYRING}\n")
    with open(path, "w") as f:
        f.write(body)
    # backports never win by themselves (priority 100): only packages asked for with -t come from there
    repo_change(r, f"added {c}-backports (used only for packages the release itself does not have)")


def apply_hotfix_sources(r):
    """Repositories TapTap sent (/etc/easyhotspot/apt/sources/*.json) → /etc/apt/sources.list.d/ehs-x-*.sources."""
    want = set()
    for f in sorted(glob.glob(os.path.join(APTDIR, "sources", "*.json"))):
        s = read_json(f, {})
        name = s.get("name", "")
        if not NAME_RE.match(name):
            continue
        keyring = f"/etc/apt/keyrings/ehs-x-{name}.gpg"
        if not os.path.exists(keyring):
            continue
        path = f"/etc/apt/sources.list.d/ehs-x-{name}.sources"
        want.add(path)
        body = (f"Types: deb\nURIs: {s['uri']}\nSuites: {s['suites']}\nComponents: {s['components']}\n"
                + (f"Architectures: {s['arch']}\n" if s.get("arch") else "") + f"Signed-By: {keyring}\n")
        try:
            cur = open(path).read()
        except OSError:
            cur = ""
        if cur != body:
            with open(path, "w") as fh:
                fh.write(body)
            repo_change(r, f"repository {name} ({s['uri']}) on, as TapTap sent")
    for path in glob.glob("/etc/apt/sources.list.d/ehs-x-*.sources"):
        if path not in want:
            os.remove(path)
            repo_change(r, f"repository {os.path.basename(path)} removed (TapTap took it back)")


def fix_clock(r):
    """`Release file ... is not valid yet`: the box's clock is in the past (no battery, no NTP yet)."""
    for url in ("https://deb.debian.org/", "https://archive.ubuntu.com/", "https://www.google.com/"):
        try:
            req = urllib.request.Request(url, method="HEAD")
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE   # the clock is why TLS might fail
            with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
                date = resp.headers.get("Date")
        except (urllib.error.URLError, OSError, ValueError):
            continue
        if date:
            rc, out = run(["date", "-s", date], timeout=10)
            if rc == 0:
                run(["hwclock", "--systohc"], timeout=10)
                repo_change(r, f"the clock was wrong: set from {url} ({date})")
                return True
    return False


def disable_source_file(r, path, reason):
    if not path.startswith("/etc/apt/sources.list.d/") or not os.path.isfile(path):
        return False
    base = os.path.basename(path)
    if base.startswith("ehs-distro") or base in ("debian.sources", "ubuntu.sources"):
        return False                                    # never the release's own archive
    _backup(path)
    os.replace(path, path + ".ehs-disabled")
    r["repos"].setdefault("disabled", []).append({"at": iso(), "file": base, "why": reason[:200]})
    repo_change(r, f"switched off {base}: it broke `apt-get update` ({reason[:120]})")
    return True


def _file_for_uri(uri):
    host = re.sub(r"^\w+://", "", uri).split("/")[0]
    for path in _source_files():
        try:
            if host and host in open(path).read():
                return path
        except OSError:
            pass
    return ""


def switch_mirror(r, osi, host):
    """The distribution's mirror the box was installed with died: use the official one."""
    official = "deb.debian.org" if osi["family"] == "debian" else "archive.ubuntu.com"
    if host in (official, "security.debian.org", "security.ubuntu.com", "ports.ubuntu.com"):
        return False
    changed = False
    for path in _source_files():
        try:
            t = open(path).read()
        except OSError:
            continue
        if host not in t:
            continue
        # only distribution lines (suite = this release); a vendor repository on that host is left alone
        if not re.search(rf"{re.escape(host)}\S*\s+{re.escape(osi['codename'])}|"
                         rf"URIs:\s*\S*{re.escape(host)}[\s\S]*?Suites:[^\n]*{re.escape(osi['codename'])}", t):
            continue
        _backup(path)
        with open(path, "w") as f:
            f.write(re.sub(rf"(https?://){re.escape(host)}(/\S*)?", lambda m: m.group(1) + official +
                           ("/debian" if osi["family"] == "debian" and "security" not in (m.group(2) or "")
                            else (m.group(2) or "")), t))
        changed = True
    if changed:
        repo_change(r, f"mirror {host} did not answer: switched to {official}")
    return changed


def apt_update(r, osi, force=False):
    """`apt-get update` until it works — or until nothing more can be fixed. → True when apt has fresh lists."""
    try:
        if not force and time.time() - os.path.getmtime(UPDATE_STAMP) < 600:
            return True
    except OSError:
        pass
    tried_clock = False
    switched = set()
    waited = 0
    for attempt in range(6):
        rc, out = run(["apt-get", "update", "-q", "-o", "Acquire::Retries=3", "-o", "DPkg::Lock::Timeout=600"],
                      timeout=1200)
        errors = [l for l in out.splitlines() if l.startswith(("E:", "W:", "Err:"))]
        if rc == 0 and not any(l.startswith(("E:", "Err:")) for l in errors):
            os.makedirs(os.path.dirname(UPDATE_STAMP), exist_ok=True)
            open(UPDATE_STAMP, "w").close()
            return True
        fixed = False
        if re.search(r"Hash Sum mismatch|File has unexpected size|Mirror sync in progress", out) and waited < 2:
            waited += 1                                 # the mirror is half-way through a sync: wait, try again
            warn("the mirror is syncing (index files changed under apt) — trying again in 30 s")
            time.sleep(30)
            fixed = True
        if "is not valid yet" in out and not tried_clock:
            tried_clock = True
            fixed = fix_clock(r)
        if not fixed:
            for line in errors:
                m = re.search(r"(https?://\S+)", line)
                uri = m.group(1) if m else ""
                if uri and re.search(r"NO_PUBKEY|not signed|does not have a Release file|40[134]\s+\w+|"
                                     r"repository .* is not signed|Malformed|EXPKEYSIG|changed its .*Label|"
                                     r"Invalid response from proxy", line):
                    f = _file_for_uri(uri)
                    if f and disable_source_file(r, f, line):
                        fixed = True
                        break
                official = "deb.debian.org" if osi["family"] == "debian" else "archive.ubuntu.com"
                if uri and (OFFLINE.search(line) or "Could not resolve" in line) and _resolves(official):
                    host = re.sub(r"^\w+://", "", uri).split("/")[0]
                    if host not in switched:
                        switched.add(host)
                        if switch_mirror(r, osi, host):      # the distribution's mirror died
                            fixed = True
                            break
                        f = _file_for_uri(uri)               # a vendor repository that is gone
                        if f and disable_source_file(r, f, line):
                            fixed = True
                            break
        if not fixed:
            r["repos"]["errors"].append({"at": iso(), "what": why(out, 4)})
            kind = "offline" if OFFLINE.search(out) and not _resolves("deb.debian.org") else "apt update failed"
            warn(f"apt-get update: {kind} — {why(out, 3)}")
            return False
    return False


def _resolves(host):
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def cmd_repos(args, r=None):
    own = r is None
    r = r or report()
    osi = os_info()
    r["os"] = osi
    if osi["family"] not in ("debian", "ubuntu"):
        warn(f"{osi['name'] or 'this system'} is not Debian or Ubuntu: repositories left alone")
        return r
    heal_dpkg(r)
    fix_sources(r, osi)
    ensure_backports(r, osi)
    apply_hotfix_sources(r)
    apt_update(r, osi, force=True)
    if own:
        save_report(r)
    return r


# ───────────────────────────────────────────────────────── installing
POLICY_RC = "/usr/sbin/policy-rc.d"
UPDATING = os.path.join(os.environ.get("EHS_UPDATES", "/var/lib/easyhotspot-updates"), "updating")     # there while an update runs
POLICY_MARK = "# EasyHotSpot: packages do not start their services while it installs them"


class NoAutoStart:
    """While packages install, their own services stay stopped (/usr/sbin/policy-rc.d → 101): Suricata, Asterisk, a
    second DHCP/DNS server… would start with the distribution's defaults and fail or fight the box ("[FAILED] Failed to
    start suricata.service"). EasyHotSpot starts what it needs once it is configured. Someone else's policy-rc.d is
    left alone."""
    def __enter__(self):
        self.mine = not os.path.exists(POLICY_RC)
        if self.mine:
            with open(POLICY_RC, "w") as f:
                f.write(f"#!/bin/sh\n{POLICY_MARK}\nexit 101\n")
            os.chmod(POLICY_RC, 0o755)
        return self

    def __exit__(self, *a):
        try:
            if self.mine and POLICY_MARK in open(POLICY_RC).read():
                os.remove(POLICY_RC)
        except OSError:
            pass


def _apt_install(names, target=None, timeout=3600):
    cmd = ["apt-get", "install"] + APT_OPTS + (["-t", target] if target else []) + names
    with NoAutoStart():
        return run(cmd, timeout=timeout)


def install_deb(pkg, spec, r):
    url, sha = spec.get("url", ""), spec.get("sha256", "")
    if not URI_RE.match(url) or not SHA_RE.match(sha):
        return False, "bad .deb spec"
    os.makedirs(DEBCACHE, mode=0o755, exist_ok=True)
    dst = os.path.join(DEBCACHE, f"{pkg}-{sha[:12]}.deb")
    if not (os.path.exists(dst) and _sha256(dst) == sha):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "EasyHotSpot-pkg/1"})
            with urllib.request.urlopen(req, timeout=120, context=ssl.create_default_context()) as resp, \
                    open(dst + ".part", "wb") as f:
                shutil.copyfileobj(resp, f, 1 << 20)
        except (urllib.error.URLError, OSError) as e:
            return False, f"download failed: {e}"
        if _sha256(dst + ".part") != sha:
            os.remove(dst + ".part")
            return False, "the downloaded .deb does not match its sha256 — refused"
        os.replace(dst + ".part", dst)
    rc, out = _apt_install([dst])
    return rc == 0, why(out)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def start_recipe(name, pkg, r, tier, foreground=False):
    script = os.path.join(RECIPES, f"{name}.sh")
    if not NAME_RE.match(name) or not os.path.isfile(script):
        return False
    me = os.path.abspath(__file__)
    if foreground:
        rc, out = run(["/bin/bash", script, pkg, me], timeout=4 * 3600)
        if rc == 0 and is_installed_or_present(pkg):
            note_pkg(r, pkg, "installed", tier, via=f"recipe:{name}")
            return True
        note_pkg(r, pkg, "failed", tier, reason="recipe_failed", detail=why(out), recipe=name)
        return False
    unit = f"ehs-recipe-{name}"
    # A compiler for half an hour beside an update made the box so slow that its database did not answer, and the update
    # was undone (28 Dec 2026): the build waits until the update is over (4 hours at most), and gives way to all else.
    later = ('n=0; while [ -e "$3" ] && [ $n -lt 480 ]; do sleep 30; n=$((n+1)); done; [ $n -eq 0 ] || sleep 120; '
             'exec /bin/bash "$0" "$1" "$2"')
    rc, out = run(["systemctl", "is-active", unit], timeout=10)
    if out.strip().startswith("active") or out.strip().startswith("activating"):
        note_pkg(r, pkg, "building", tier, recipe=name, detail="already building")
        return True
    rc, out = run(["systemd-run", "--unit", unit, "--collect", "--quiet", "--nice=10",
                   "-p", "IOSchedulingClass=idle", "-p", "CPUWeight=5", "-p", "IOWeight=5", "-p", "TimeoutStartSec=infinity",
                   "/bin/bash", "-c", later, script, pkg, me, UPDATING], timeout=30)
    if rc != 0:
        note_pkg(r, pkg, "failed", tier, reason="recipe_failed", detail=why(out), recipe=name)
        return False
    note_pkg(r, pkg, "building", tier, recipe=name,
             detail=f"building in the background (journalctl -u {unit}); this can take 20–60 minutes")
    say(f"{pkg}: building from source in the background ({unit})")
    return True


def is_installed_or_present(pkg):
    return is_installed(pkg) or shutil.which(pkg) is not None


def cmd_install(args):
    r = report()
    r["run"] = getattr(args, "run", "") or r.get("run", "manual")
    osi = os_info()
    r["os"] = osi
    conf = hotfix_conf()
    items = manifest(getattr(args, "manifest", None) or MANIFEST)
    tier = getattr(args, "tier", "all")
    only = set(getattr(args, "only", None) or [])
    if tier != "all":
        items = [i for i in items if i["tier"] == tier]
    if only:
        items = [i for i in items if i["pkg"] in only]
    if getattr(args, "retry_failed", False):
        failed = {p for p, v in r["packages"].items() if v.get("state") == "failed"}
        items = [i for i in items if i["pkg"] in failed] or items
    items = [i for i in items if not i["only"] or i["only"] == osi["family"]]
    skip = set(conf["skip"])
    for i in items:
        if i["pkg"] in skip:
            note_pkg(r, i["pkg"], "skipped", i["tier"], detail="skipped on TapTap's or the owner's word")
    items = [i for i in items if i["pkg"] not in skip]

    with Lock():
        if not getattr(args, "no_repos", False):
            cmd_repos(argparse.Namespace(force=False), r)
        missing = [i for i in items if not is_installed(i["pkg"]) and
                   not any(is_installed(a) for a in i["alts"] + conf["aliases"].get(i["pkg"], []))]
        for i in items:                                 # fixed since the last run (by hand, a recipe, a hotfix)
            if i not in missing and r["packages"].get(i["pkg"], {}).get("state") in ("failed", "building"):
                r["packages"].pop(i["pkg"], None)
        if not missing:
            say("every package EasyHotSpot needs is installed")
            save_report(r)
            return r

        say("installing: " + " ".join(i["pkg"] for i in missing))
        # 1. pick a name apt can install for each package
        plain, later = [], []
        for i in missing:
            names = [i["pkg"]] + conf["aliases"].get(i["pkg"], []) + i["alts"]
            pick = next((n for n in names if has_candidate(n)), None)
            if pick and i["pkg"] not in conf["backports"]:
                plain.append((i, pick))
            else:
                later.append(i)
        # 2. all together (fast); when that fails, one by one so one bad package does not stop the rest
        if plain:
            rc, out = _apt_install([p for _, p in plain])
            if rc == 0:
                for i, p in plain:
                    note_pkg(r, i["pkg"], "installed", i["tier"], via=p if p != i["pkg"] else "")
            else:
                warn("installing them together failed — trying one by one: " + why(out, 3))
                heal_dpkg(r)
                for i, p in plain:
                    if is_installed(p):
                        note_pkg(r, i["pkg"], "installed", i["tier"], via=p if p != i["pkg"] else "")
                        continue
                    rc1, out1 = _apt_install([p])
                    if rc1 != 0 and classify(out1) in ("dpkg_interrupted", "lock", "conffile", "dpkg_error"):
                        heal_dpkg(r)
                        rc1, out1 = _apt_install([p])
                    if rc1 == 0:
                        note_pkg(r, i["pkg"], "installed", i["tier"], via=p if p != i["pkg"] else "")
                    else:
                        i["_why"] = (classify(out1), why(out1))
                        later.append(i)
        # 3. the harder ways
        for i in later:
            pkg, t = i["pkg"], i["tier"]
            done = False
            names = [pkg] + conf["aliases"].get(pkg, []) + i["alts"]
            if (i["backports"] or pkg in conf["backports"]) and osi["codename"]:
                bp = f"{osi['codename']}-backports"
                for n in names:
                    if any(s == bp for _, s in madison(n)):
                        rc, out = _apt_install([n], target=bp)
                        if rc == 0:
                            note_pkg(r, pkg, "installed", t, via=f"{bp}:{n}")
                            done = True
                            break
                        i["_why"] = (classify(out), why(out))
            if not done and pkg in conf["debs"]:
                ok, detail = install_deb(pkg, conf["debs"][pkg], r)
                if ok:
                    note_pkg(r, pkg, "installed", t, via="deb")
                    done = True
                else:
                    i["_why"] = ("deb_failed", detail)
            recipe = i["recipe"] if i["recipe"] else ""
            if not done and pkg in conf["recipes"] and not recipe:
                recipe = f"{pkg}-source"
            if not done and recipe and not getattr(args, "no_recipes", False):
                done = start_recipe(recipe, pkg, r, t, foreground=getattr(args, "foreground_recipes", False))
            if not done:
                reason, detail = i.get("_why") or ("no_candidate", f"no release, alias or backport has {pkg}")
                note_pkg(r, pkg, "failed", t, reason=reason, detail=detail, module=i["module"])
                warn(f"{pkg}: not installed ({reason}) — reported to TapTap, the rest goes on")
        save_report(r)
    say(f"packages: {len(r['failed'])} failed, {len(r['building'])} building"
        + (f" — core missing: {', '.join(r['core_failed'])}" if r["core_failed"] else ""))
    return r


# ───────────────────────────────────────────────────────── hotfixes
def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def pinned_key():
    try:
        k = open(PUBKEY).read().strip().lower()
        return k if re.fullmatch(r"[0-9a-f]{64}", k) else ""
    except OSError:
        return ""


def pin_key(hexkey):
    """Pin TapTap's hotfix key once (the repository's packaging/taptap-hotfix.pub wins over a key TapTap sent)."""
    shipped = os.path.join(HERE, "taptap-hotfix.pub")
    try:
        s = open(shipped).read().strip().lower()
        if re.fullmatch(r"[0-9a-f]{64}", s):
            hexkey = s
    except OSError:
        pass
    if not re.fullmatch(r"[0-9a-f]{64}", hexkey or ""):
        return False
    cur = pinned_key()
    if cur and cur != hexkey and not os.path.exists(shipped):
        return False                                    # never re-pinned silently
    if cur == hexkey:
        return True
    os.makedirs(ETC, exist_ok=True)
    with open(PUBKEY, "w") as f:
        f.write(hexkey + "\n")
    os.chmod(PUBKEY, 0o644)
    say(f"TapTap hotfix key pinned: {hexkey[:16]}…")
    return True


def verify(hf):
    """TapTap signed sha256(canonical(hotfix without "sig")) with Ed25519. → (ok, why)."""
    pub = pinned_key()
    if not pub:
        return False, "no TapTap hotfix key pinned on this box"
    sig = str(hf.get("sig", "")).lower()
    if not re.fullmatch(r"[0-9a-f]{128}", sig):
        return False, "not signed"
    body = {k: v for k, v in hf.items() if k != "sig"}
    digest = hashlib.sha256(canonical(body)).digest()
    try:                                                # the app's Python has cryptography; plain python3 may not
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub)).verify(bytes.fromhex(sig), digest)
            return True, ""
        except Exception:                               # noqa: BLE001 — InvalidSignature or a bad key
            return False, "signature does not match TapTap's key"
    except ImportError:
        pass
    with tempfile.TemporaryDirectory() as d:            # OpenSSL 3 checks Ed25519 just as well
        pem = os.path.join(d, "k.pem")
        with open(pem, "w") as f:
            f.write("-----BEGIN PUBLIC KEY-----\n" + base64.b64encode(SPKI_ED25519 + bytes.fromhex(pub)).decode()
                    + "\n-----END PUBLIC KEY-----\n")
        with open(os.path.join(d, "m"), "wb") as f:
            f.write(digest)
        with open(os.path.join(d, "s"), "wb") as f:
            f.write(bytes.fromhex(sig))
        rc, out = run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", pem, "-rawin",
                       "-in", os.path.join(d, "m"), "-sigfile", os.path.join(d, "s")], timeout=20)
        return (rc == 0 and "Success" in out), ("" if rc == 0 else "signature does not match TapTap's key")


def lifeline_id():
    try:
        tok = open(LIFELINE_TOKEN).read().strip()
    except OSError:
        return ""
    return hashlib.sha256(tok.encode()).hexdigest()[:32]


def check_hotfix(hf, aid=""):
    """Everything a hotfix must be before one operation of it runs. → (ok, why)."""
    if not isinstance(hf, dict):
        return False, "not a hotfix"
    hid = str(hf.get("id", ""))
    if not re.fullmatch(r"[A-Za-z0-9\-]{6,40}", hid):
        return False, "bad id"
    ok, msg = verify(hf)
    if not ok:
        return False, msg
    target_aid, target_inst = str(hf.get("aid") or ""), str(hf.get("install") or "")
    if target_aid and target_aid.upper() != (aid or "").upper():
        return False, "this hotfix is for another box"
    if target_inst and target_inst != lifeline_id():
        return False, "this hotfix is for another installation"
    if not target_aid and not target_inst:
        return False, "this hotfix names no box"
    try:
        if int(hf.get("expires", 0)) < now():
            return False, "expired"
    except (TypeError, ValueError):
        return False, "no expiry"
    if hid in report().get("hotfixes", {}) and report()["hotfixes"][hid].get("state") in ("applied", "failed"):
        return False, "already applied"
    ops = hf.get("ops")
    if not isinstance(ops, list) or not 1 <= len(ops) <= 20:
        return False, "no operations"
    for op in ops:
        ok, msg = check_op(op)
        if not ok:
            return False, f"{op.get('op') if isinstance(op, dict) else '?'}: {msg}"
    return True, ""


def check_op(op):
    if not isinstance(op, dict) or op.get("op") not in OPS:
        return False, "unknown operation"
    k = op["op"]
    pk = op.get("package", "")
    if k in ("alias", "deb", "recipe", "skip", "unskip") and not PKG_RE.match(str(pk)):
        return False, "bad package name"
    if k == "apt_source":
        if not NAME_RE.match(str(op.get("name", ""))) or not URI_RE.match(str(op.get("uri", ""))) \
                or not URI_RE.match(str(op.get("key_url", ""))) or not FPR_RE.match(str(op.get("key_fpr", ""))):
            return False, "a repository needs a name, an https address, an https key address and its fingerprint"
        if not all(SUITE_RE.match(s) for s in str(op.get("suites", "")).split()) or not str(op.get("suites", "")).split():
            return False, "bad suites"
        if not all(COMP_RE.match(c) for c in str(op.get("components", "main")).split()):
            return False, "bad components"
        if op.get("arch") and not re.fullmatch(r"[a-z0-9]{2,12}", str(op["arch"])):
            return False, "bad architecture"
    elif k == "components":
        if not isinstance(op.get("components"), list) or not all(COMP_RE.match(str(c)) for c in op["components"]):
            return False, "bad components"
    elif k == "backports":
        if not isinstance(op.get("packages", []), list) or not all(PKG_RE.match(str(p)) for p in op.get("packages", [])):
            return False, "bad packages"
    elif k == "pin":
        if not re.fullmatch(r"[a-z0-9+.\-*]{1,80}", str(op.get("package", ""))) \
                or not re.fullmatch(r"[a-zA-Z]=[A-Za-z0-9.\-_ ]{1,60}", str(op.get("release", ""))):
            return False, "bad pin"
        try:
            if not -10 <= int(op.get("priority")) <= 990:
                return False, "priority out of range (never above 990)"
        except (TypeError, ValueError):
            return False, "bad priority"
    elif k == "alias":
        if not isinstance(op.get("use"), list) or not all(PKG_RE.match(str(p)) for p in op["use"]):
            return False, "bad alias"
    elif k == "deb":
        if not URI_RE.match(str(op.get("url", ""))) or not SHA_RE.match(str(op.get("sha256", ""))):
            return False, "a .deb needs an https address and its sha256"
    elif k == "recipe":
        if not NAME_RE.match(str(op.get("recipe", ""))) \
                or not os.path.isfile(os.path.join(RECIPES, f"{op.get('recipe')}.sh")):
            return False, "this box has no such recipe"
    elif k == "debconf":
        if not isinstance(op.get("lines"), list) or not all(DEBCONF_RE.match(str(l)) for l in op["lines"]):
            return False, "bad debconf lines"
    elif k == "disable_source":
        if not SOURCE_FILE_RE.match(str(op.get("file", ""))):
            return False, "bad file name"
    elif k == "mirror":
        if not URI_RE.match(str(op.get("uri", ""))):
            return False, "a mirror needs an https address"
    elif k == "retry":
        p = op.get("packages", "failed")
        if p != "failed" and (not isinstance(p, list) or not all(PKG_RE.match(str(x)) for x in p)):
            return False, "bad packages"
    return True, ""


def _fetch_key(url, fpr, dst):
    req = urllib.request.Request(url, headers={"User-Agent": "EasyHotSpot-pkg/1"})
    with urllib.request.urlopen(req, timeout=60, context=ssl.create_default_context()) as resp:
        data = resp.read(1 << 20)
    with tempfile.TemporaryDirectory() as d:
        raw = os.path.join(d, "key")
        with open(raw, "wb") as f:
            f.write(data)
        rc, out = run(["gpg", "--batch", "--with-colons", "--show-keys", raw], timeout=30)
        fprs = {l.split(":")[9].upper() for l in out.splitlines() if l.startswith("fpr:") and len(l.split(":")) > 9}
        if rc != 0 or fpr.upper() not in fprs:
            raise ValueError(f"the key at {url} is not {fpr} (it has {', '.join(sorted(fprs)) or 'no key'})")
        out_gpg = os.path.join(d, "key.gpg")
        rc, out = run(["gpg", "--batch", "--yes", "--dearmor", "-o", out_gpg, raw], timeout=30)
        if rc != 0:                                     # already binary
            shutil.copyfile(raw, out_gpg)
        os.makedirs("/etc/apt/keyrings", mode=0o755, exist_ok=True)
        shutil.copyfile(out_gpg, dst)
        os.chmod(dst, 0o644)


def apply_op(op, r, osi, steps, retry):
    k = op["op"]
    conf = hotfix_conf()
    if k == "apt_source":
        name = op["name"]
        _fetch_key(op["key_url"], op["key_fpr"], f"/etc/apt/keyrings/ehs-x-{name}.gpg")
        os.makedirs(os.path.join(APTDIR, "sources"), mode=0o755, exist_ok=True)
        write_json(os.path.join(APTDIR, "sources", f"{name}.json"),
                   {"name": name, "uri": op["uri"], "suites": op["suites"], "components": op.get("components", "main"),
                    "arch": op.get("arch", "")})
        steps.append(f"repository {name} added (key {op['key_fpr'][-16:]})")
        retry["update"] = True
    elif k == "components":
        global DEB_COMPS, UBU_COMPS                     # noqa: PLW0603 — this run only; fix_sources reads them
        extra = [c for c in op["components"] if c not in _comps(osi)]
        if osi["family"] == "ubuntu":
            UBU_COMPS = UBU_COMPS + extra
        else:
            DEB_COMPS = DEB_COMPS + extra
        fix_sources(r, osi)
        steps.append("components on: " + " ".join(op["components"]))
        retry["update"] = True
    elif k == "backports":
        ensure_backports(r, osi)
        if op.get("packages"):
            save_conf("backports.json", sorted(set(conf["backports"]) | set(op["packages"])))
            retry["pkgs"] |= set(op["packages"])
        steps.append("backports on" + (f" for {', '.join(op['packages'])}" if op.get("packages") else ""))
        retry["update"] = True
    elif k == "pin":
        name = re.sub(r"[^a-z0-9\-]", "-", op["package"])[:40]
        with open(f"/etc/apt/preferences.d/ehs-{name}", "w") as f:
            f.write(f"# EasyHotSpot (TapTap hotfix)\nPackage: {op['package']}\nPin: release {op['release']}\n"
                    f"Pin-Priority: {int(op['priority'])}\n")
        steps.append(f"pinned {op['package']} to {op['release']} ({op['priority']})")
        retry["update"] = True
    elif k == "alias":
        a = conf["aliases"]
        a[op["package"]] = list(dict.fromkeys(op["use"]))[:5]
        save_conf("aliases.json", a)
        steps.append(f"{op['package']}: also try {', '.join(op['use'])}")
        retry["pkgs"].add(op["package"])
    elif k == "deb":
        d = conf["debs"]
        d[op["package"]] = {"url": op["url"], "sha256": op["sha256"]}
        save_conf("debs.json", d)
        steps.append(f"{op['package']}: .deb from {op['url'][:80]}")
        retry["pkgs"].add(op["package"])
    elif k == "recipe":
        rc_ = sorted(set(conf["recipes"]) | {op["package"]})
        save_conf("recipes.json", rc_)
        item = next((i for i in manifest() if i["pkg"] == op["package"]), {"tier": "feature"})
        start_recipe(op["recipe"], op["package"], r, item["tier"])
        steps.append(f"{op['package']}: recipe {op['recipe']} started")
    elif k == "debconf":
        rc, out = run(["debconf-set-selections"], input_text="\n".join(op["lines"]) + "\n", timeout=30)
        if rc != 0:
            raise RuntimeError("debconf-set-selections: " + why(out, 2))
        steps.append(f"{len(op['lines'])} installer answer(s) set")
    elif k == "disable_source":
        path = "/etc/apt/sources.list.d/" + op["file"]
        if disable_source_file(r, path, "TapTap asked"):
            steps.append(f"{op['file']} switched off")
            retry["update"] = True
        else:
            steps.append(f"{op['file']}: nothing to switch off")
    elif k == "mirror":
        host = re.sub(r"^\w+://", "", op["uri"]).split("/")[0]
        changed = False
        for path in _source_files():
            t = open(path).read()
            new = re.sub(r"https?://(deb\.debian\.org/debian|archive\.ubuntu\.com/ubuntu|[A-Za-z0-9.\-]+/debian(?!-)"
                         r"|[A-Za-z0-9.\-]+/ubuntu(?!-))", op["uri"].rstrip("/"), t)
            if new != t:
                _backup(path)
                open(path, "w").write(new)
                changed = True
        steps.append(f"mirror switched to {host}" if changed else "mirror: no distribution source to switch")
        retry["update"] = True
    elif k == "skip":
        save_conf("skip.json", sorted(set(conf["skip"]) | {op["package"]}))
        note_pkg(r, op["package"], "skipped", detail="skipped on TapTap's word")
        steps.append(f"{op['package']}: skipped from now on")
    elif k == "unskip":
        save_conf("skip.json", sorted(set(conf["skip"]) - {op["package"]}))
        r["packages"].pop(op["package"], None)
        retry["pkgs"].add(op["package"])
        steps.append(f"{op['package']}: back on the list")
    elif k == "retry":
        p = op.get("packages", "failed")
        if p == "failed":
            retry["failed"] = True
        else:
            retry["pkgs"] |= set(p)
        steps.append("retry " + ("everything that failed" if p == "failed" else ", ".join(p)))
    elif k == "rerun_install":
        retry["rerun"] = True
        steps.append("re-run the installer")


def cmd_hotfix(args):
    try:
        hf = json.load(open(args.file))
    except (OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": f"cannot read: {e}"}))
        return 2
    ok, msg = check_hotfix(hf, args.aid or "")
    hid = str(hf.get("id", "?"))[:40] if isinstance(hf, dict) else "?"
    r = report()
    if not ok:
        if msg != "already applied":
            r["hotfixes"][hid] = {"state": "refused", "detail": msg, "at": iso(), "reported": False}
            save_report(r)
        warn(f"hotfix {hid} refused: {msg}")
        print(json.dumps({"ok": False, "error": msg}))
        return 1
    say(f"applying TapTap hotfix {hid}: " + (hf.get("title") or "")[:120])
    r["hotfixes"][hid] = {"state": "applying", "at": iso(), "title": str(hf.get("title", ""))[:160], "reported": False}
    save_report(r)
    osi = os_info()
    steps, retry = [], {"update": False, "pkgs": set(), "failed": False, "rerun": False}
    failed = ""
    with Lock():
        for op in hf["ops"]:
            try:
                apply_op(op, r, osi, steps, retry)
            except Exception as e:                      # noqa: BLE001 — one operation failing ends this hotfix
                failed = f"{op.get('op')}: {e}"[:400]
                warn(f"hotfix {hid}: {failed}")
                break
        if not failed and retry["update"]:
            apply_hotfix_sources(r)
            apt_update(r, osi, force=True)
        save_report(r)
    if not failed and (retry["pkgs"] or retry["failed"] or retry["update"]):
        ns = argparse.Namespace(tier="all", only=sorted(retry["pkgs"]) if retry["pkgs"] and not retry["failed"] else None,
                                retry_failed=retry["failed"] or not retry["pkgs"], run=f"hotfix:{hid}",
                                no_recipes=False, manifest=None, no_repos=True)
        r = cmd_install(ns)
    if not failed and retry["rerun"]:
        inst = os.path.join(APP, "install.sh")
        rc, out = run(["systemd-run", "--unit", "ehs-reinstall", "--collect", "--quiet", "/bin/bash", inst, "--repair"],
                      timeout=30)
        steps.append("installer started again (ehs-reinstall)" if rc == 0 else f"could not start the installer: {why(out, 2)}")
    r = report()
    still = [p for p in (retry["pkgs"] or set(r.get("failed", []))) if p in r.get("failed", [])]
    state = "failed" if failed else "applied"
    r["hotfixes"][hid] = {"state": state, "at": iso(), "title": str(hf.get("title", ""))[:160], "steps": steps[-20:],
                          "detail": failed or (f"still failing: {', '.join(still)}" if still else "all good"),
                          "still_failed": still, "reported": False}
    save_report(r)
    say(f"hotfix {hid}: {state} — {r['hotfixes'][hid]['detail']}")
    print(json.dumps({"ok": not failed, "state": state, "steps": steps, "still_failed": still}))
    return 0 if not failed else 1


def cmd_reported(args):
    """The check-in reached TapTap: these hotfix results were delivered."""
    r = report()
    for item in args.ids:                               # "<id>" or "<id>:<state TapTap has>"
        hid, _, state = item.partition(":")
        h = r["hotfixes"].get(hid)
        if h and (not state or h.get("state") == state):
            h["reported"] = True
    save_report(r)
    return 0


# ───────────────────────────────────────────────────────── the lifeline (an install that could not finish)
LIFE_UNITS = {
    "ehs-lifeline.service": "[Unit]\nDescription=EasyHotSpot lifeline to TapTap (install not finished)\n"
                            "After=network-online.target\nWants=network-online.target\n"
                            "ConditionPathExists=/etc/easyhotspot/lifeline.token\n\n[Service]\nType=oneshot\n"
                            "ExecStart=/usr/bin/python3 -I {me} lifeline --once\nTimeoutStartSec=4h\n",
    "ehs-lifeline.timer": "[Unit]\nDescription=EasyHotSpot lifeline to TapTap every 5 minutes\n\n[Timer]\n"
                          "OnBootSec=90\nOnUnitInactiveSec=300\nRandomizedDelaySec=30\n\n[Install]\n"
                          "WantedBy=timers.target\n",
}


def cmd_lifeline_on(args=None):
    if not os.path.exists(LIFELINE_TOKEN):
        os.makedirs(ETC, exist_ok=True)
        with open(LIFELINE_TOKEN, "w") as f:
            f.write(os.urandom(32).hex() + "\n")
        os.chmod(LIFELINE_TOKEN, 0o600)
    me = os.path.abspath(__file__)
    for name, body in LIFE_UNITS.items():
        with open(f"/etc/systemd/system/{name}", "w") as f:
            f.write(body.replace("{me}", me))
    run(["systemctl", "daemon-reload"], timeout=60)
    run(["systemctl", "enable", "--now", "ehs-lifeline.timer"], timeout=60)
    say(f"lifeline to TapTap on (id {lifeline_id()[:12]}…): support sees this install and can send a fix")
    return 0


def cmd_lifeline_off(args=None):
    run(["systemctl", "disable", "--now", "ehs-lifeline.timer"], timeout=60)
    say("lifeline off: the box's normal TapTap check-in takes over")
    return 0


def _post(url, body, timeout=30):
    raw = json.dumps(body).encode()
    req = urllib.request.Request(url, data=raw, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "EasyHotSpot-lifeline/1"})
    with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
        return json.loads(resp.read(1 << 20) or b"{}")


def installed_fully():
    if not os.path.exists("/etc/easyhotspot/ehs.env"):
        return False
    rc, out = run(["systemctl", "is-active", "ehs-web"], timeout=10)
    return out.strip().startswith("active")


def cmd_lifeline(args):
    try:
        token = open(LIFELINE_TOKEN).read().strip()
    except OSError:
        print("no lifeline token — `ehs-pkg.py lifeline-on` first")
        return 2
    if installed_fully() and not report().get("core_failed"):
        cmd_lifeline_off()
        return 0
    r = report()
    mid = ""
    try:
        mid = hashlib.sha256(open("/etc/machine-id").read().strip().encode()).hexdigest()[:32]
    except OSError:
        pass
    osi = r.get("os") or os_info()
    body = {"v": 1, "token": token, "mid": mid, "host": socket.gethostname()[:63], "os": osi,
            "report": _report_for_taptap(r), "stage": _install_stage()}
    try:
        ans = _post(TAPTAP + "/api/fleet/v1/lifeline", body)
    except (urllib.error.URLError, OSError, ValueError) as e:
        warn(f"lifeline: TapTap not reachable ({e})")
        return 1
    if ans.get("hotfix_pub"):
        pin_key(str(ans["hotfix_pub"]))
    if ans.get("acked"):
        cmd_reported(argparse.Namespace(ids=[str(x) for x in ans["acked"]][:60]))
    for hf in (ans.get("hotfixes") or [])[:5]:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(hf, f)
        try:
            cmd_hotfix(argparse.Namespace(file=f.name, aid=""))
        finally:
            os.unlink(f.name)
    return 0


def _install_stage():
    if os.path.exists("/etc/easyhotspot/ehs.env"):
        return "configured"
    if os.path.exists(os.path.join(APP, "venv", "bin", "python")):
        return "app"
    return "packages"


def _report_for_taptap(r=None):
    """What TapTap gets: the trouble only (not the full package list)."""
    r = r or report()
    pk = {p: {k: v for k, v in e.items() if k in ("state", "tier", "reason", "detail", "via", "tries", "module",
                                                   "recipe", "at")}
          for p, e in r.get("packages", {}).items()}
    for e in pk.values():
        if "detail" in e:
            e["detail"] = str(e["detail"])[:600]
    return {"v": 1, "at": r.get("at", ""), "run": r.get("run", ""), "os": r.get("os", {}), "packages": pk,
            "failed": r.get("failed", []), "core_failed": r.get("core_failed", []), "building": r.get("building", []),
            "repos": {"changes": r.get("repos", {}).get("changes", [])[-10:],
                      "disabled": r.get("repos", {}).get("disabled", [])[-10:],
                      "errors": r.get("repos", {}).get("errors", [])[-5:]},
            "hotfixes": {k: {x: y for x, y in v.items() if x != "reported"}
                         for k, v in r.get("hotfixes", {}).items() if not v.get("reported")}}


# ───────────────────────────────────────────────────────── small commands
def cmd_status(args):
    r = report()
    if args.json:
        print(json.dumps(_report_for_taptap(r), indent=1))
        return 0
    osi = r.get("os") or os_info()
    print(f"\n  {osi.get('name', '')}  ·  last run {r.get('at', 'never')} ({r.get('run', '')})")
    if not r.get("packages"):
        print("  Every package EasyHotSpot needs is installed.\n")
    for p, e in sorted(r.get("packages", {}).items(), key=lambda x: (x[1].get("state") != "failed", x[0])):
        mark = {"failed": "\033[31m✗", "building": "\033[33m…", "skipped": "\033[90m–"}.get(e.get("state"), "\033[32m✓")
        print(f"  {mark} {p:<22}\033[0m {e.get('state', ''):<9} {e.get('tier', ''):<8} "
              f"{e.get('reason') or e.get('via') or ''}  {str(e.get('detail', ''))[:90]}")
    for hid, h in sorted(r.get("hotfixes", {}).items(), key=lambda x: x[1].get("at", "")):
        print(f"  hotfix {hid}: {h.get('state')} — {h.get('title', '')} {h.get('detail', '')}"[:150])
    print()
    return 0


def cmd_skip(args, on=True):
    conf = hotfix_conf()
    s = set(conf["skip"])
    s = s | {args.pkg} if on else s - {args.pkg}
    save_conf("skip.json", sorted(s))
    r = report()
    if on:
        note_pkg(r, args.pkg, "skipped", detail="skipped by the owner")
    else:
        r["packages"].pop(args.pkg, None)
    save_report(r)
    say(f"{args.pkg}: {'skipped' if on else 'back on the list'}")
    return 0


def cmd_recipe_done(args):
    r = report()
    item = next((i for i in manifest() if i["pkg"] == args.pkg), {"tier": "feature"})
    old = r["packages"].get(args.pkg, {})
    if int(args.rc) == 0 and is_installed_or_present(args.pkg):
        note_pkg(r, args.pkg, "installed", item["tier"], via=f"recipe:{old.get('recipe', '')}")
    else:
        note_pkg(r, args.pkg, "failed", item["tier"], reason="recipe_failed", recipe=old.get("recipe", ""),
                 detail=f"the build ended with code {args.rc} — journalctl -u ehs-recipe-{old.get('recipe', '')}")
    save_report(r)
    return 0


def main():
    ap = argparse.ArgumentParser(prog="ehs-pkg")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("repos")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("install")
    p.add_argument("--tier", choices=("core", "feature", "all"), default="all")
    p.add_argument("--only", nargs="*")
    p.add_argument("--retry-failed", action="store_true")
    p.add_argument("--run", default="manual")
    p.add_argument("--no-recipes", action="store_true")
    p.add_argument("--foreground-recipes", action="store_true")
    p.add_argument("--no-repos", action="store_true")
    p.add_argument("--manifest")
    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("hotfix")
    p.add_argument("file")
    p.add_argument("--aid", default="")
    p = sub.add_parser("reported")
    p.add_argument("ids", nargs="*")
    p = sub.add_parser("pin")
    p.add_argument("key")
    p = sub.add_parser("lifeline")
    p.add_argument("--once", action="store_true")
    sub.add_parser("lifeline-on")
    sub.add_parser("lifeline-off")
    p = sub.add_parser("skip")
    p.add_argument("pkg")
    p = sub.add_parser("unskip")
    p.add_argument("pkg")
    p = sub.add_parser("recipe-done")
    p.add_argument("pkg")
    p.add_argument("rc")
    a = ap.parse_args()
    if a.cmd != "status" and os.geteuid() != 0:
        sys.exit("ehs-pkg must run as root")
    if a.cmd == "repos":
        with Lock():
            cmd_repos(a)
        return 0
    if a.cmd == "install":
        r = cmd_install(a)
        return 20 if r.get("core_failed") else (10 if r.get("failed") else 0)
    if a.cmd == "pin":
        return 0 if pin_key(a.key.strip().lower()) else 1
    fn = {"status": cmd_status, "hotfix": cmd_hotfix, "reported": cmd_reported, "lifeline": cmd_lifeline,
          "lifeline-on": cmd_lifeline_on, "lifeline-off": cmd_lifeline_off, "skip": lambda x: cmd_skip(x, True),
          "unskip": lambda x: cmd_skip(x, False), "recipe-done": cmd_recipe_done}[a.cmd]
    return fn(a) or 0


if __name__ == "__main__":
    sys.exit(main())
