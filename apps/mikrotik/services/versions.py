"""Versions of a MikroTik's configuration, kept on the box's own git service.

Every router gets a repository (mikrotik-<name>) with one commit per version:

    export.rsc        the whole configuration (/export terse show-sensitive), the date line taken out so that
                      only real changes make a new version
    sections/*.rsc    the same, one file per menu (ip-firewall-filter.rsc …): easy to read and compare
    router.backup     the router's own binary backup of that moment (exact restore on the same router)
    router.json       identity, model, RouterOS version, serial number

A version is recorded
  * right after the box changes the router (a security fix, load balancing, …), with who asked for it,
  * when someone changes it elsewhere (WinBox, the web page, another admin, a script): the router's own change
    history (/system history) is read every two minutes, and its entries become the commit message,
  * when RouterOS is updated (tagged routeros-<version>), and at least once a day.

A version goes back onto a router (the same one, or another: "push") in one of three ways:
  apply   only the menus that differ are rewritten (no reboot). Before, the router saves a backup and arms a
          5-minute safety switch that loads it again by itself; the box switches it off once it can still
          reach the router. A change that cuts the router off is undone by the router itself.
  exact   the router's own .backup of that version is loaded (same router; it reboots)
  load    the router is reset and loads the export (any router; it reboots) — to replace a dead router

Voucher copies on the router (comment "EHS:…") and the shared blocklist are left out: the box keeps those itself,
and they would make a new version every minute.
"""
import contextlib
import hashlib
import io
import json
import logging
import re
import threading
import time
from collections import Counter, OrderedDict
from datetime import datetime

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from ..models import ConfigJob, MikroTik
from . import routeros

log = logging.getLogger("ehs.mikrotik.versions")

PREFIX = "mikrotik-"
APPLY_FILE, LOAD_FILE, BEFORE, RESTORE = "ehs-apply.rsc", "ehs-load.rsc", "ehs-before", "ehs-restore.backup"
MARKER, SAFETY = "ehs-apply-done", "ehs-safety"
SAFETY_MINUTES = 5
CHECK_EVERY = 120                  # seconds between change checks (the beat task)
DAILY = 24 * 3600                  # a version at least once a day, even when nothing seemed to change
REBOOT_WAIT, APPLY_WAIT, POLL = 300, 120, 5
VERBS = {"add", "set", "remove", "enable", "disable", "unset", "edit", "comment", "move", "print"}
# menus worth sharing between routers: pushed by default (the rest can be ticked)
SHARE = ["/ip firewall filter", "/ip firewall nat", "/ip firewall mangle", "/ip firewall raw", "/ip firewall address-list",
         "/ip firewall layer7-protocol", "/ipv6 firewall filter", "/ipv6 firewall address-list", "/queue type",
         "/queue simple", "/queue tree", "/ip hotspot profile", "/ip hotspot user profile", "/ip hotspot walled-garden",
         "/ip hotspot walled-garden ip", "/ip dns", "/ip dns static", "/ip service", "/radius", "/radius incoming",
         "/system ntp client", "/system ntp client servers", "/system clock", "/snmp", "/snmp community", "/user group",
         "/system scheduler", "/system script", "/tool netwatch", "/ip proxy", "/ip proxy access", "/system logging",
         "/system logging action", "/tool mac-server", "/tool mac-server mac-winbox", "/ip neighbor discovery-settings"]
# never sent to another router: what makes a router itself
OWN = {"/system identity", "/interface ethernet", "/system routerboard settings", "/system license", "/certificate",
       "/interface wireguard", "/interface wireguard peers"}
LABELS = {"/ip firewall filter": "firewall rules", "/ip firewall nat": "NAT", "/ip firewall mangle": "mangle",
          "/ip firewall address-list": "address lists", "/ip address": "addresses", "/ip route": "routes",
          "/ip hotspot profile": "hotspot profiles", "/ip hotspot user profile": "hotspot user profiles",
          "/queue simple": "simple queues", "/queue tree": "queue tree", "/ip dhcp-server": "DHCP servers",
          "/ip dhcp-server network": "DHCP networks", "/ip pool": "address pools", "/ip dns": "DNS",
          "/ip dns static": "DNS records", "/interface bridge port": "bridge ports", "/interface bridge": "bridges",
          "/interface vlan": "VLANs", "/system identity": "name", "/ip service": "services", "/user group": "user groups",
          "/system scheduler": "scheduler", "/system script": "scripts", "/radius": "RADIUS",
          "/interface wireless": "wireless", "/interface wifi": "Wi-Fi"}


class VersionError(Exception):
    pass


# ============================================================================== talking to the router
class SSHLink:
    """One SSH session to the router: run commands, put and get files (SFTP)."""

    def __init__(self, mt, timeout=20):
        import paramiko
        self.mt = mt
        self.cli = paramiko.SSHClient()
        self.cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.cli.connect(mt.host, port=mt.ssh_port or 22, username=mt.username, password=mt.password, timeout=timeout,
                         banner_timeout=timeout, auth_timeout=timeout, allow_agent=False, look_for_keys=False)
        self._sftp = None

    def run(self, cmd, timeout=60):
        _, out, err = self.cli.exec_command(cmd, timeout=timeout)
        text = out.read().decode("utf-8", "replace") + err.read().decode("utf-8", "replace")
        return text.replace("\r\n", "\n").replace("\r", "")

    def sftp(self):
        if self._sftp is None:
            try:
                self._sftp = self.cli.open_sftp()
            except Exception as e:                                 # noqa: BLE001 — RouterOS says "Channel closed"
                raise VersionError(f"{self.mt.name} refused to exchange files over SFTP ({e}). The box's login needs the "
                                   f"ftp right (System › Users › Groups), and SSH must be on.") from None
        return self._sftp

    def put(self, name, data):
        self.sftp().putfo(io.BytesIO(data if isinstance(data, bytes) else data.encode()), name)

    def get(self, name):
        buf = io.BytesIO()
        self.sftp().getfo(name, buf)
        return buf.getvalue()

    def close(self):
        with contextlib.suppress(Exception):
            if self._sftp:
                self._sftp.close()
        with contextlib.suppress(Exception):
            self.cli.close()


def same_version(v):
    """"7.24.5 (stable)" and "7.24.5" are one version: the two ways the router reports it (not an upgrade)."""
    return str(v or "").split(" ")[0].strip()


@contextlib.contextmanager
def link(mt):
    try:
        ln = SSHLink(mt)
    except ImportError:
        raise VersionError("paramiko is not installed (pip install paramiko)") from None
    except Exception as e:                                               # noqa: BLE001
        msg = str(e)
        if "Authentication" in type(e).__name__ or "authentication" in msg.lower():
            raise VersionError(f"{mt.name} refused the box's login over SSH. If the API works, the login's user group needs "
                               f"the ssh right: /user group set [find name=easyhotspot] policy=read,write,api,test,ftp,"
                               f"reboot,sensitive,ssh,sniff") from None
        if "refused" in msg.lower() or "Unable to connect" in msg:
            raise VersionError(f"{mt.host}:{mt.ssh_port} refused SSH: switch on IP › Services › ssh on {mt.name} "
                               f"(the box reads and puts back the configuration over SSH).") from None
        raise VersionError(f"Cannot reach {mt.name} over SSH ({mt.host}:{mt.ssh_port}): {msg[:120]}") from None
    try:
        yield ln
    finally:
        ln.close()


BAD = re.compile(r"^(syntax error|expected end of command|bad command name|input does not match|failure:|"
                 r"no such item|invalid value)", re.M | re.I)


def _bad(out):
    return bool(BAD.search(out or ""))


def _q(s):
    """A RouterOS string in double quotes."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("\n", " ") + '"'


def export(ln, mt):
    v7 = not mt.version or not mt.version.startswith("6")
    tries = ["/export terse show-sensitive", "/export terse", "/export"] if v7 else ["/export terse", "/export"]
    last = ""
    for cmd in tries:
        out = ln.run(cmd, timeout=180)
        if out.strip() and not _bad(out.splitlines()[0] if out.strip() else out) and "/" in out:
            return out
        last = out
    raise VersionError(f"{mt.name} did not give its configuration: {last.strip()[:160] or 'no answer'}")


def _flash(ln):
    """Folder that survives a reboot on routers with a separate flash (older RouterBOARDs): "flash/" or ""."""
    out = ln.run('/file print terse where name="flash"', timeout=20)
    return "flash/" if re.search(r"name=flash\b", out) else ""


def backup_file(ln):
    """The router's own binary backup of now, unencrypted (the repository is private to the box)."""
    fl = _flash(ln)
    name = f"{fl}ehs-version"
    out = ln.run(f"/system backup save name={name} dont-encrypt=yes", timeout=120)
    if _bad(out):
        out = ln.run(f"/system backup save name={name}", timeout=120)         # RouterOS 6 without dont-encrypt
    try:
        return ln.get(f"{name}.backup")
    finally:
        ln.run(f'/file remove "{name}.backup"', timeout=20)


def facts(ln):
    """Serial number and firmware from /system routerboard (empty on CHR / x86)."""
    out = ln.run("/system routerboard print", timeout=20)
    f = {}
    for k in ("serial-number", "model", "current-firmware"):
        m = re.search(rf"{k}:\s*(\S.*)", out)
        if m:
            f[k.replace("-", "_")] = m.group(1).strip()
    return f


# ============================================================================== reading an export
DATE = re.compile(r"^# .*?\bby RouterOS (\S+).*$")


def normalize(text):
    """Stable text: one command per line, no date header, no trailing spaces, no voucher copies or blocklist."""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "").split("\n")
    lines, cur = [], ""
    for ln in raw:                                     # RouterOS wraps long lines with a trailing backslash
        if cur:
            ln = cur + ln.lstrip()
            cur = ""
        if ln.endswith("\\") and not ln.endswith("\\\\"):
            cur = ln[:-1]
            continue
        lines.append(ln.rstrip())
    out, path = [], ""
    for ln in lines:
        m = DATE.match(ln)
        if m:
            out.append(f"# RouterOS {m.group(1)}")
            continue
        if ln.startswith("#") or not ln.strip():
            if ln.startswith("# ") and ("software id" in ln or "model =" in ln or "serial number" in ln):
                out.append(ln)
            continue
        s = ln.strip()
        if s.startswith("/") and not _verb_at(s):         # "/ip firewall filter" on its own: the classic format
            path = s
            continue
        if not s.startswith("/") and path:
            s = f"{path} {s}"
        if _volatile(s):
            continue
        out.append(s)
    return "\n".join(out).strip() + "\n"


def _verb_at(line):
    words = line.split(" ")
    for i, w in enumerate(words[1:], 1):
        if w in VERBS:
            return i
        if "=" in w or w.startswith("["):
            return None
    return None


def _volatile(line):
    if line.startswith("/ip hotspot user add") and re.search(r'comment="?EHS:', line):
        return True                                       # voucher copies: the box has the codes
    if line.startswith("/ip firewall address-list add") and "EHS Shield" in line:
        return True                                       # the shared blocklist: refreshed all day long
    return False


def path_of(line):
    i = _verb_at(line)
    return " ".join(line.split(" ")[:i]) if i else ""


def verb_of(line):
    i = _verb_at(line)
    return line.split(" ")[i] if i else ""


def sections(text):
    """{"/ip firewall filter": [lines…]} in export order (comments left out)."""
    out = OrderedDict()
    for ln in (text or "").splitlines():
        if not ln.startswith("/"):
            continue
        p = path_of(ln)
        if p:
            out.setdefault(p, []).append(ln)
    return out


def label(path):
    return LABELS.get(path) or path.lstrip("/")


def summary(old, new):
    """What changed, per menu: [{"path", "label", "added", "removed"}] (old/new: sections() or text)."""
    if isinstance(old, str):
        old = sections(old)
    if isinstance(new, str):
        new = sections(new)
    out = []
    for p in list(new) + [p for p in old if p not in new]:
        a, b = Counter(old.get(p, [])), Counter(new.get(p, []))
        added, removed = sum((b - a).values()), sum((a - b).values())
        if added or removed:
            out.append({"path": p, "label": label(p), "added": added, "removed": removed})
    return out


def summary_text(items, limit=4):
    if not items:
        return ""
    parts = [f"{i['label']} " + " ".join(x for x in (f"+{i['added']}" if i["added"] else "",
                                                     f"−{i['removed']}" if i["removed"] else "") if x) for i in items[:limit]]
    more = len(items) - limit
    return ", ".join(parts) + (f" and {more} more" if more > 0 else "")


def section_file(path):
    return "sections/" + (path.strip("/").replace(" ", "-") or "root") + ".rsc"


IFACE_PARAM = re.compile(r'(?<!\S)(?P<k>[a-z-]*interface[a-z-]*|interfaces|ports|master-port)=(?P<v>"[^"]*"|\S+)')


def interfaces_in(text):
    """Interface names a configuration refers to (interface=, in-interface=, interfaces=, ports …)."""
    names = set()
    for m in IFACE_PARAM.finditer(text or ""):
        for v in m.group("v").strip('"').split(","):
            v = v.strip()
            if v and v not in ("all", "none", "dynamic", "!dynamic") and not v.startswith("*"):
                names.add(v)
    return sorted(names)


def rename_interfaces(text, mapping):
    """Swap interface names in the parameters that name interfaces (ether1 → ether2)."""
    mapping = {k: v for k, v in (mapping or {}).items() if k and v and k != v}
    if not mapping:
        return text
    return IFACE_PARAM.sub(lambda m: f"{m.group('k')}={_swap(m.group('v'), mapping)}", text)


def _swap(value, mapping):
    quoted = value.startswith('"')
    vals = [mapping.get(v.strip(), v.strip()) for v in value.strip('"').split(",")]
    val = ",".join(vals)
    return _q(val) if (quoted or " " in val) else val


# ============================================================================== the repository
def repo_for(mt):
    from apps.forge.models import Repo
    from apps.forge.services import git as G
    name = (mt.versions or {}).get("repo")
    r = Repo.objects.filter(name=name).first() if name else None
    if r is None:
        base = (PREFIX + (slugify(mt.name)[:40] or mt.pk.hex[:8])).strip("-")
        name = base
        if Repo.objects.filter(name=name).exists():
            name = f"{base}-{mt.pk.hex[:6]}"
        r = Repo.objects.filter(name=name).first() or Repo.objects.create(
            name=name, description=f"MikroTik “{mt.name}” — every version of its configuration", is_config=True)
        MikroTik.objects.filter(pk=mt.pk).update(versions={**(mt.versions or {}), "repo": r.name})
        mt.versions = {**(mt.versions or {}), "repo": r.name}
    if not G.path(r).exists():
        G.init(r)
    return r


def _blob(r, rev, file):
    from apps.forge.services import git as G
    try:
        data, _n = G.blob(r, rev, file, limit=None)
        return data
    except G.GitError:
        return None


def head_text(r):
    from apps.forge.services import git as G
    if not G.resolve(r, r.default_branch):
        return ""
    return (_blob(r, r.default_branch, "export.rsc") or b"").decode("utf-8", "replace")


README = """# {name} — configuration versions

Kept by EasyHotSpot. Every change to this MikroTik's configuration is a commit: made by the box (with who asked
for it), made elsewhere (WinBox, another admin — from the router's own change history), or a RouterOS update
(tagged `routeros-<version>`).

* `export.rsc` — the whole configuration (`/export terse show-sensitive`)
* `sections/` — the same, one file per menu
* `router.backup` — the router's own backup of that moment (exact restore on this router)
* `router.json` — model, RouterOS version, serial number

Put a version back, compare, download or push it to another MikroTik on the box: MikroTik › {name} › Versions.
Voucher copies and the shared blocklist are not in it: the box keeps those itself.

Passwords are in these files. Keep this repository private.
"""


def _lock(mt, seconds=900):
    return cache.add(f"mt:versions:lock:{mt.pk}", 1, seconds)


def _unlock(mt):
    cache.delete(f"mt:versions:lock:{mt.pk}")


def _state(mt, **kw):
    mt.versions = {**(MikroTik.objects.filter(pk=mt.pk).values_list("versions", flat=True).first() or {}), **kw}
    MikroTik.objects.filter(pk=mt.pk).update(versions=mt.versions)


def capture(mt, reason="", by="", history=None, force=False, locked=False, ln=None, outside=False):
    """Read the router's configuration and commit it when it changed (or when `force`).
    Returns {"sha", "changed", "summary", "text"}; {"busy": True} when another capture holds the router."""
    from apps.forge.services import git as G
    if not locked and not _lock(mt, 300):
        return {"busy": True}
    try:
        r = repo_for(mt)
        before = head_text(r)
        with (contextlib.nullcontext(ln) if ln else link(mt)) as ln:
            text = normalize(export(ln, mt))
            changed = text != before
            back = None
            if (changed or force) and mt.versions_backup:
                with contextlib.suppress(Exception):
                    back = backup_file(ln)
            info = facts(ln) if (changed or force) else {}
        old_meta = json.loads((_blob(r, r.default_branch, "router.json") or b"{}") or b"{}") if before else {}
        ver = (re.search(r"^# RouterOS (\S+)", text, re.M) or [None, mt.version])[1] or mt.version
        if not changed and not force:
            _state(mt, checked=timezone.now().isoformat(), error="", version=ver)
            return {"sha": None, "changed": False, "summary": [], "text": text}
        items = summary(before, text)
        meta = {"name": mt.name, "identity": mt.identity, "board": mt.board, "version": ver, "host": mt.host, **info}
        files = {"export.rsc": text.encode(), "router.json": (json.dumps(meta, indent=1, sort_keys=True) + "\n").encode(),
                 "README.md": README.format(name=mt.name).encode()}
        secs = sections(text)
        for p, lines in secs.items():
            files[section_file(p)] = ("\n".join(lines) + "\n").encode()
        if G.resolve(r, r.default_branch):
            for item in G.tree(r, r.default_branch, "sections"):
                if item["path"] not in files:
                    files[item["path"]] = None
        if back:
            files["router.backup"] = back
        upgraded = before and old_meta.get("version") and same_version(old_meta.get("version")) != same_version(ver)
        subject = reason or (f"RouterOS updated {old_meta.get('version')} → {ver}" if upgraded else
                             "First version" if not before else "Changed on the router")
        what = summary_text(items) if before else ""
        body = []
        if what:
            body.append("Changed: " + what)
        for h in history or []:
            body.append(f"• {h.get('action') or 'change'}" + (f" — {h['by']}" if h.get("by") else "")
                        + (f" ({h['time']})" if h.get("time") else ""))
        message = (subject + (f" — {what}" if what and what not in subject and len(subject) < 70 else ""))[:200]
        if body:
            message += "\n\n" + "\n".join(body)
        sha = G.commit_files(r, r.default_branch, files, message, by or "EasyHotSpot")
        if sha and upgraded:
            with contextlib.suppress(G.GitError):
                G.tag(r, f"routeros-{ver}", sha, f"RouterOS {ver} on {mt.name}", by or "EasyHotSpot")
        if sha:
            r.last_push = timezone.now()
            r.save(update_fields=["last_push", "updated"])
        _state(mt, sha=sha or (mt.versions or {}).get("sha"), at=timezone.now().isoformat(), checked=timezone.now().isoformat(),
               error="", version=ver, summary=what, count=(mt.versions or {}).get("count", 0) + (1 if sha else 0))
        if sha and before and outside:                      # changed outside the box: tell whoever watches alerts
            with contextlib.suppress(Exception):
                from apps.monitoring.services import notify
                notify("info", "mikrotik", f"{mt.name}: configuration changed on the router",
                       (what or "") + ("\n" + "\n".join(body[1:]) if len(body) > 1 else ""), dedupe_minutes=0)
        return {"sha": sha, "changed": changed, "summary": items, "text": text}
    except VersionError as e:
        _state(mt, error=str(e)[:300], checked=timezone.now().isoformat())
        raise
    finally:
        if not locked:
            _unlock(mt)


# ============================================================================== noticing changes
def history(mt):
    """The router's change history (newest first) and RouterOS version, over the API: a light call."""
    with routeros.api(mt) as c:
        rows = c.get_resource("/system/history").get()
        res = (c.get_resource("/system/resource").get() or [{}])[0]
    hist = [{"action": h.get("action", ""), "by": h.get("by", ""), "time": h.get("time", "")} for h in rows[:40]]
    return hist, res.get("version", "")


def _fp(hist, version):
    return hashlib.sha1(json.dumps([hist[:20], version], sort_keys=True).encode()).hexdigest()


def watch(mt, now=None):
    """One router's change check: a version when its history moved, RouterOS changed, or once a day.
    Returns the capture result, or None when nothing was due."""
    now = now or time.time()
    st = mt.versions or {}
    if st.get("error") and now - st.get("retry_at", 0) < 600:
        return None                                        # SSH refused: try again in ten minutes, not every two
    try:
        hist, version = history(mt)
    except Exception as e:                                 # noqa: BLE001 — offline: the poll says so already
        log.debug("versions: %s offline (%s)", mt, e)
        return None
    fp = _fp(hist, version)
    last_at = st.get("at")
    stale = not last_at or (timezone.now() - datetime.fromisoformat(last_at)).total_seconds() > DAILY
    if fp == st.get("fp") and not stale and st.get("sha"):
        return None
    seen = {json.dumps(h, sort_keys=True) for h in st.get("seen", [])}
    fresh = [h for h in hist if json.dumps(h, sort_keys=True) not in seen] if "seen" in st else []
    mine = mt.username
    reason = ""
    if version and st.get("version") and same_version(version) != same_version(st.get("version")):
        reason = f"RouterOS updated {st.get('version')} → {version}"
    elif fresh and all(h.get("by") == mine for h in fresh):
        from .rosterm import who                       # the box's login, but a person typing in its terminal?
        typist = who(mt)
        reason = f"Changed in the box's terminal by {typist}" if typist else "Changed by the box"
    elif fresh:
        who = sorted({h.get("by") or "someone" for h in fresh if h.get("by") != mine}) or ["someone"]
        reason = f"Changed on the router by {', '.join(who)}"
    try:
        by = reason.rsplit(" by ", 1)[1] if reason.startswith("Changed in the box's terminal") else (fresh[0].get("by") if fresh else "")
        outside = not reason.startswith(("Changed by the box", "RouterOS updated", "Changed in the box's terminal"))
        before = st.get("sha")
        res = capture(mt, reason=reason, by=by or "", history=fresh[:15], outside=outside)
    except VersionError as e:
        _state(mt, retry_at=now, error=str(e)[:300])
        return {"error": str(e)}
    if outside and before and res.get("sha") and res.get("changed"):
        note_outside(mt, before, res, by or "someone")
    if not res.get("busy"):
        _state(mt, fp=fp, seen=hist[:20], retry_at=0)
    return res


# what customers' vouchers change on a router — TapTap's voucher work goes straight to the router on purpose
# (plans and speeds — /ip hotspot user profile — are settings: they go through the box)
VOUCHER_PATHS = {"/ip hotspot user", "/ip hotspot active", "/ip hotspot cookie", "/ip hotspot host",
                 "/ip hotspot ip-binding"}


def note_outside(mt, before, res, by):
    """A change made on a router the box is the brain of, not through the box (TapTap's own script, WinBox, another
    admin): voucher work is expected; anything else is listed on the router's TapTap tab, with Undo (only those
    menus are put back as they were — apps/taptap/handoff.py brings TapTap's other changes through the box)."""
    if mt.mode != "hotspot":
        return None
    paths = [i["path"] for i in res.get("summary") or [] if i["path"] not in VOUCHER_PATHS]
    if not paths:
        return None
    rec = {"at": timezone.now().isoformat(), "before": before, "sha": res["sha"], "by": str(by)[:60],
           "paths": paths[:20], "what": summary_text([i for i in res["summary"] if i["path"] in paths])[:300]}
    setup = dict(mt.setup or {})
    setup["outside"] = ([rec] + list(setup.get("outside") or []))[:20]
    mt.setup = setup
    type(mt).objects.filter(pk=mt.pk).update(setup=setup)
    return rec


def undo_outside(mt, sha, by):
    """Put the menus an outside change touched back as they were before it (Change only what differs, with the
    router's 5-minute safety switch). → the ConfigJob"""
    rec = next((r for r in (mt.setup or {}).get("outside") or [] if r.get("sha") == sha), None)
    if rec is None:
        raise VersionError("That change is not in the list any more.")
    if rec.get("undone"):
        raise VersionError("That change was already put back.")
    r = repo_for(mt)
    job = ConfigJob.objects.create(router=mt, repo=r.name, sha=rec["before"], mode="apply", sections=rec["paths"],
                                   by=str(by)[:60], title=f"Undo the change by {rec.get('by')}: {rec.get('what')}"[:200])
    setup = dict(mt.setup or {})
    setup["outside"] = [dict(x, undone=timezone.now().isoformat(), undone_by=str(by)[:60]) if x.get("sha") == sha else x
                        for x in setup.get("outside") or []]
    mt.setup = setup
    type(mt).objects.filter(pk=mt.pk).update(setup=setup)
    start(job)
    return job


def capture_soon(mt, reason, by="", delay=8):
    """After the box changed the router: a version within seconds, with who asked for it."""
    if not mt.versions_on:
        return

    def go():
        from ..tasks import capture_config
        if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
            threading.Thread(target=_later, args=(str(mt.pk), reason, by, delay), daemon=True).start()
        else:
            capture_config.apply_async(args=[str(mt.pk), reason, by], countdown=delay)
    transaction.on_commit(go)


def _later(pk, reason, by, delay):
    from django.db import connection
    time.sleep(delay)
    try:
        mt = MikroTik.objects.filter(pk=pk).first()
        if mt:
            capture(mt, reason=reason, by=by)
    except Exception as e:                                 # noqa: BLE001
        log.info("versions: capture after change failed: %s", e)
    finally:
        connection.close()


# ============================================================================== versions as the page shows them
def listing(mt, n=60, skip=0):
    from apps.forge.services import git as G
    r = repo_for(mt)
    if not G.resolve(r, r.default_branch):
        return r, [], {}
    commits = G.log(r, r.default_branch, n=n, skip=skip)
    tags = {}
    # annotated tags point at a tag object: %(*objectname) is the commit it names
    out = G.git(r, "for-each-ref", "--format=%(refname:short)%00%(*objectname)%00%(objectname)", "refs/tags", check=False)
    for ln in (out.stdout or "").splitlines():
        name, deref, obj = (ln.split("\0") + ["", ""])[:3]
        tags.setdefault(deref or obj, []).append(name)
    for c in commits:
        c["tags"] = tags.get(c["sha"], [])
        c["good"] = any(t.startswith("good-") for t in c["tags"])
        c["has_backup"] = bool(G.git(r, "ls-tree", c["sha"], "router.backup", check=False).stdout.strip())
        c["lines"] = [x[2:] for x in c["body"].splitlines() if x.startswith("• ")]
        ch = [x for x in c["body"].splitlines() if x.startswith("Changed: ")]
        c["changed"] = ch[0][9:] if ch else ""
    return r, commits, tags


def text_at(r, sha):
    data = _blob(r, sha, "export.rsc")
    if data is None:
        raise VersionError("That version has no export.")
    return data.decode("utf-8", "replace")


def compare(mt, a, b):
    """Two versions of a router (b may be "now": read from the router). → {summary, patch, a, b}"""
    import difflib
    r = repo_for(mt)
    ta = text_at(r, a)
    if b == "now":
        with link(mt) as ln:
            tb = normalize(export(ln, mt))
    else:
        tb = text_at(r, b)
    patch = "".join(difflib.unified_diff(ta.splitlines(True), tb.splitlines(True), f"{a[:8]}", b if b == "now" else b[:8], n=2))
    return {"summary": summary(ta, tb), "patch": patch[:400000], "same": ta == tb}


def mark_good(mt, sha, by):
    from apps.forge.services import git as G
    r = repo_for(mt)
    name = f"good-{timezone.localtime().strftime('%Y%m%d-%H%M%S')}"
    G.tag(r, name, sha, f"Known good, marked by {by}", by)
    return name


# ============================================================================== putting a version on a router
def wrap(line, n, tag):
    return f':do {{ {line} }} on-error={{ :log warning "{tag}: line {n} failed" }}'


def plan(current, target, only=None, skip_own=False):
    """The RouterOS script that turns `current` into `target`, menu by menu.
    Lists (add …) are replaced whole; settings (set …) are set again. → (script, [paths it touches])"""
    cur, tgt = sections(current), sections(target)
    out, touched, n = [], [], 0
    for p in list(tgt) + [p for p in cur if p not in tgt]:
        if only and p not in only:
            continue
        if skip_own and p in OWN:
            continue
        c, t = cur.get(p, []), tgt.get(p, [])
        if c == t:
            continue
        touched.append(p)
        c_add, t_add = [x for x in c if verb_of(x) == "add"], [x for x in t if verb_of(x) == "add"]
        c_rest, t_rest = [x for x in c if verb_of(x) != "add"], [x for x in t if verb_of(x) != "add"]
        out.append(f"# {label(p)}")
        if c_add != t_add:
            if c_add:
                n += 1
                out.append(wrap(f"{p} remove [find dynamic=no]", n, "ehs-apply"))
            for x in t_add:
                n += 1
                out.append(wrap(x, n, "ehs-apply"))
        if c_rest != t_rest:
            for x in t_rest:
                n += 1
                out.append(wrap(x, n, "ehs-apply"))
    return ("\n".join(out) + "\n" if out else ""), touched


def keep_access(mt):
    """Lines that keep the box able to reach the router after a reset (its user and the API/SSH services)."""
    u, pw = _q(mt.username), _q(mt.password)
    lines = [f':if ([:len [/user find name={u}]] = 0) do={{ /user add name={u} password={pw} group=full }} '
             f'else={{ /user set [find name={u}] password={pw} group=full }}',
             '/ip service set [find name="api"] disabled=no', '/ip service set [find name="ssh"] disabled=no']
    if mt.username != "admin":            # after a reset "admin" has no password: give it the box's
        lines.append(f'/user set [find name="admin"] password={pw}')
    return lines


def load_script(mt, target):
    out = [":delay 15s", "# loaded by EasyHotSpot after a reset"]
    n = 0
    for ln in target.splitlines():
        if ln.startswith("/"):
            n += 1
            out.append(wrap(ln, n, "ehs-load"))
    out += keep_access(mt)
    return "\n".join(out) + "\n"


def reachable(mt):
    try:
        routeros.probe(mt, save=False)
        return True
    except Exception:                                      # noqa: BLE001
        return False


def wait_back(mt, seconds):
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(POLL)
        if reachable(mt):
            return True
    return False


def source_text(job):
    from apps.forge.models import Repo
    r = Repo.objects.filter(name=job.repo).first()
    if not r:
        raise VersionError(f"The repository {job.repo} is gone.")
    return text_at(r, job.sha), r


def preview(job, current=None):
    """What a job will send: (script, touched paths, [interface names missing on the target])."""
    target, _r = source_text(job)
    target = rename_interfaces(target, job.mapping)
    if job.mode == "load":
        return load_script(job.router, target), list(sections(target)), []
    if job.mode == "exact":
        return "/system backup load name=ehs-restore.backup", [], []
    if current is None:
        with link(job.router) as ln:
            current = normalize(export(ln, job.router))
    other = bool(job.source_id) and job.source_id != job.router_id
    script, touched = plan(current, target, only=job.sections or None, skip_own=other and not job.sections)
    return script, touched, []


def start(job):
    """Run a job in the background, after the request's transaction committed."""
    def go():
        from ..tasks import run_config_job
        if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
            threading.Thread(target=_run_thread, args=(str(job.pk),), daemon=True).start()
        else:
            run_config_job.delay(str(job.pk))
    transaction.on_commit(go)


def _run_thread(pk):
    from django.db import connection
    try:
        run(ConfigJob.objects.get(pk=pk))
    finally:
        connection.close()


def run(job):
    mt = job.router
    if not _lock(mt, 1800):
        job.say("Another version is being recorded or put back on this router — try again in a minute.")
        job.state, job.finished = "failed", timezone.now()
        job.save(update_fields=["state", "finished", "updated"])
        return job
    job.state = "running"
    job.save(update_fields=["state", "updated"])
    try:
        what = job.title if job.mode == "script" else (
            f"version {job.sha[:8]}" + (f" of {job.source.name}" if job.source_id and job.source_id != mt.pk else ""))
        job.say(f"Recording {mt.name}'s present configuration first (so this can be undone)…")
        before = capture(mt, reason=f"Before: {what}" if job.mode == "script" else f"Before putting back {what}",
                         by=job.by, force=False, locked=True)
        job.say(f"  {'recorded as ' + before['sha'][:8] if before.get('sha') else 'already recorded'}")
        {"apply": _apply, "exact": _exact, "load": _load, "script": _script}[job.mode](job, mt, before.get("text") or "", what)
    except (VersionError, Exception) as e:                  # noqa: BLE001
        log.warning("config job %s: %s", job.pk, e)
        job.say(f"Stopped: {e}")
        job.state = "failed"
    finally:
        if job.state in ("running", "queued"):
            job.state = "done"
        job.finished = timezone.now() if job.state != "watching" else None
        job.save()
        _unlock(mt)
    return job


def _apply(job, mt, current, what):
    target, _r = source_text(job)
    target = rename_interfaces(target, job.mapping)
    other = bool(job.source_id) and job.source_id != mt.pk
    script, touched = plan(current, target, only=job.sections or None, skip_own=other and not job.sections)
    if not script:
        job.say("Nothing to change: the router already has that configuration.")
        return
    job.script = script
    job.say(f"Changing {len(touched)} menu(s): {', '.join(label(p) for p in touched)[:400]}")
    _send(job, mt, script, what)


def _script(job, mt, current, what):
    """Settings from the Configure tab: the planned commands, one by one, with the same safety switch."""
    lines = [x for x in (job.script or "").splitlines() if x.strip()]
    if not any(not x.startswith("#") for x in lines):
        job.say("Nothing to send.")
        return
    out, n = [], 0
    for x in lines:
        if x.startswith("#"):
            out.append(x)
        else:
            n += 1
            out.append(wrap(x, n, "ehs-apply"))
    job.say(f"Sending {n} command(s) to {mt.name}.")
    _send(job, mt, "\n".join(out) + "\n", what)


RUN_SCRIPT, RUNNER = "ehs-apply", "ehs-apply-run"
# what the router's own scripts may do on the box's behalf: never more than the box's login has (else RouterOS refuses)
POL = "read,write,test,reboot,sensitive,ftp"


def _remove(res, **match):
    for r in res.get(**match):
        if all(r.get(k) == v for k, v in match.items()):
            res.remove(id=r["id"])


def _api_flash(c):
    return "flash/" if any(f.get("name") == "flash" for f in c.get_resource("/file").get(name="flash")) else ""


def _send(job, mt, script, what):
    """Over the API (not SSH files): the change becomes a script on the router, a 5-minute safety switch is armed,
    and the router's scheduler runs the script a second later, on its own — so it finishes even if the change cuts
    the connection, and needs no SFTP."""
    body = script + f'/system script add name="{MARKER}" source=""\n'
    try:
        with routeros.api(mt, timeout=30) as c:
            fl = _api_flash(c)
            scripts, sched = c.get_resource("/system/script"), c.get_resource("/system/scheduler")
            for n in (MARKER, RUN_SCRIPT):
                _remove(scripts, name=n)
            for n in (SAFETY, RUNNER):
                _remove(sched, name=n)
            scripts.add(name=RUN_SCRIPT, source=body, policy=POL, comment="EasyHotSpot: the change being made")
            bk = c.get_resource("/system/backup")
            try:
                bk.call("save", {"name": f"{fl}{BEFORE}", "dont-encrypt": "yes"})
            except Exception:                                      # noqa: BLE001 — RouterOS 6 without dont-encrypt
                bk.call("save", {"name": f"{fl}{BEFORE}"})
            undo = f'/system scheduler remove [find name="{SAFETY}"]; /system backup load name={fl}{BEFORE}.backup password=""'
            sched.add(name=SAFETY, interval=f"{SAFETY_MINUTES}m", policy=POL, **{"on-event": undo},
                      comment="EasyHotSpot: puts the configuration back unless the box confirms")
            job.say(f"Safety switch armed: {mt.name} goes back by itself in {SAFETY_MINUTES} minutes unless the box can still reach it.")
            sched.add(name=RUNNER, interval="1s", policy=POL, comment="EasyHotSpot: runs the change once",
                      **{"on-event": f'/system scheduler remove [find name="{RUNNER}"]; /system script run {RUN_SCRIPT}'})
    except routeros.RouterError as e:
        raise VersionError(str(e)) from None
    except Exception as e:                                         # noqa: BLE001
        msg = routeros.router_message(e)
        if "permission" in msg.lower() or "not enough" in msg.lower():
            raise VersionError(f"{mt.name} refused: {msg}. The box's login needs the read, write, test, reboot, sensitive "
                               f"and ftp rights (System › Users › Groups).") from None
        raise VersionError(f"{mt.name} refused the change: {msg}") from None
    job.state = "watching"
    job.save(update_fields=["state", "script", "updated"])
    job.say("Sent. Waiting for the router to finish…")
    done = False
    end = time.time() + APPLY_WAIT
    while time.time() < end and not done:
        time.sleep(POLL)
        with contextlib.suppress(Exception), routeros.api(mt, timeout=10) as c:
            done = bool([r for r in c.get_resource("/system/script").get(name=MARKER) if r.get("name") == MARKER])
    if not done or not reachable(mt):
        job.say(f"The box cannot reach {mt.name} now. If it stays cut off, the safety switch puts the old "
                f"configuration back by itself (in about {SAFETY_MINUTES} minutes).")
        return                                             # follow_up() finishes it
    _confirm(job, mt, what)


def _confirm(job, mt, what):
    with routeros.api(mt, timeout=20) as c:
        fl = _api_flash(c)
        scripts, sched = c.get_resource("/system/script"), c.get_resource("/system/scheduler")
        _remove(sched, name=SAFETY)
        _remove(sched, name=RUNNER)
        bad = [x.get("message", "") for x in c.get_resource("/log").get() if "ehs-apply: line" in (x.get("message") or "")]
        for n in (MARKER, RUN_SCRIPT):
            _remove(scripts, name=n)
        _remove(c.get_resource("/file"), name=f"{fl}{BEFORE}.backup")
    job.say("The box still reaches the router: safety switch off, change kept.")
    if bad:
        job.say(f"{len(bad)} line(s) were refused by the router (see its log): " + "; ".join(b[-60:] for b in bad[:5]))
    after = capture(mt, reason=what if job.mode == "script" else
                    f"Put back {what}" if not job.source_id or job.source_id == mt.pk else f"Pushed {what}", by=job.by, locked=True)
    job.say(f"Recorded as {after['sha'][:8]}." if after.get("sha") else "Recorded.")
    job.state = "done"


def _exact(job, mt, current, what):
    from apps.forge.models import Repo
    r = Repo.objects.filter(name=job.repo).first()
    data = _blob(r, job.sha, "router.backup") if r else None
    if not data:
        raise VersionError("That version has no .backup file (switch on “keep the router's backup” for the next ones), "
                           "use “Reset and load” instead.")
    if job.source_id and job.source_id != mt.pk:
        raise VersionError("A router's own .backup only goes back on the same router. To copy it to another, use "
                           "“Reset and load” or “Change only what differs”.")
    with link(mt) as ln:
        fl = _flash(ln)
        ln.put(fl + RESTORE, data)
        ln.run('/system script remove [find name="ehs-restore"]', timeout=20)
        ln.run(f'/system script add name="ehs-restore" source="/system backup load name={fl}{RESTORE} password=\\"\\""', timeout=20)
        job.say(f"Uploaded the backup ({len(data) // 1024} KB). {mt.name} loads it and restarts…")
        with contextlib.suppress(Exception):
            ln.run("/system script run ehs-restore", timeout=15)
    _after_reboot(job, mt, f"Put back exactly {what}")


def _load(job, mt, current, what):
    target, _r = source_text(job)
    target = rename_interfaces(target, job.mapping)
    script = load_script(mt, target)
    job.script = script
    with link(mt) as ln:
        fl = _flash(ln)
        ln.put(fl + LOAD_FILE, script)
        cmd = f"/system reset-configuration no-defaults=yes skip-backup=yes run-after-reset={fl}{LOAD_FILE}"
        ln.run('/system script remove [find name="ehs-load"]', timeout=20)
        ln.run(f'/system script add name="ehs-load" source="{cmd}"', timeout=20)
        job.say(f"{mt.name} resets and loads {what} ({sum(1 for x in target.splitlines() if x.startswith('/'))} lines). "
                f"It restarts: a minute or two.")
        with contextlib.suppress(Exception):
            ln.run("/system script run ehs-load", timeout=15)
    _after_reboot(job, mt, f"Reset and loaded {what}")


def _after_reboot(job, mt, reason):
    job.state = "watching"
    job.save(update_fields=["state", "script", "updated"])
    time.sleep(min(20, REBOOT_WAIT))
    if not wait_back(mt, REBOOT_WAIT):
        job.say(f"{mt.name} is not back after {REBOOT_WAIT // 60} minutes. The box keeps looking; check the router "
                f"if it stays away.")
        return
    job.say(f"{mt.name} is back.")
    after = capture(mt, reason=reason, by=job.by, locked=True)
    job.say(f"Recorded as {after['sha'][:8]}." if after.get("sha") else "Recorded.")
    job.state = "done"


def follow_up(job):
    """A job left watching (the router was cut off): did it come back with the change, or did the switch fire?"""
    mt = job.router
    age = (timezone.now() - job.updated).total_seconds()
    if not reachable(mt):
        if age > 3600:
            job.say("The router has not come back for an hour. Check it.")
            job.state, job.finished = "failed", timezone.now()
            job.save()
        return job
    if not _lock(mt, 600):
        return job
    try:
        with routeros.api(mt, timeout=15) as c:
            armed = any(r.get("name") == SAFETY for r in c.get_resource("/system/scheduler").get(name=SAFETY))
            done = any(r.get("name") == MARKER for r in c.get_resource("/system/script").get(name=MARKER))
        if job.mode in ("apply", "script") and armed and done:
            _confirm(job, mt, job.title if job.mode == "script" else f"version {job.sha[:8]}")
        elif job.mode in ("apply", "script") and not armed:
            job.say("The safety switch put the old configuration back (the box could not reach the router).")
            job.state = "reverted"
            capture(mt, reason=f"Safety switch put the configuration back (after {job.title or job.sha[:8]})", by="EasyHotSpot", locked=True)
        else:
            job.say(f"{mt.name} is back.")
            capture(mt, reason=f"After putting back version {job.sha[:8]}", by=job.by, locked=True)
            job.state = "done"
        job.finished = timezone.now()
        job.save()
    except VersionError as e:
        job.say(str(e))
        job.save()
    finally:
        _unlock(mt)
    return job


# ============================================================================== downloads
def archive(r, sha):
    from apps.forge.services import git as G
    return G.git(r, "archive", "--format=zip", f"--prefix={r.name}-{sha[:8]}/", G.rev_ok(sha), text=False)


def bundle(r):
    """The whole history as one file: `git clone router.bundle` gives the repository back anywhere."""
    import os
    import tempfile
    from apps.forge.services import git as G
    with tempfile.TemporaryDirectory() as tmp:
        f = os.path.join(tmp, "x.bundle")
        G.git(r, "bundle", "create", f, "--all")
        with open(f, "rb") as h:
            return h.read()


def router_interfaces(mt):
    """The interface names a router has (for mapping a pushed configuration)."""
    with routeros.api(mt) as c:
        return sorted({r.get("name") for r in c.get_resource("/interface").get() if r.get("name")})


def push_plan(source, sha, target):
    """What a push needs to know: the source's menus (with the ones shared by default ticked) and the interface
    names it uses that the target lacks."""
    r = repo_for(source)
    text = text_at(r, sha)
    secs = sections(text)
    menus = [{"path": p, "label": label(p), "lines": len(v), "share": p in SHARE, "own": p in OWN} for p, v in secs.items()]
    try:
        have = router_interfaces(target)
    except Exception:                                       # noqa: BLE001
        have = []
    used = interfaces_in(text)
    missing = [i for i in used if have and i not in have]
    # bridges, VLANs and other interfaces the configuration itself makes are not "missing"
    made = set(re.findall(r"^/interface \S+(?: \S+)* add [^\n]*?name=(\"[^\"]*\"|\S+)", text, re.M))
    missing = [i for i in missing if i not in {m.strip('"') for m in made}]
    return {"menus": menus, "missing": missing, "have": have}
