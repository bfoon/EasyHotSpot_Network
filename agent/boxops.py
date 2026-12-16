"""
Root-agent commands for the box's own upkeep:

  pkg_hotfix   a hotfix TapTap sent with the check-in: handed to packaging/ehs-pkg.py, which checks TapTap's
               signature itself (the web app only carries it) and applies it in the background
               (systemd unit ehs-hotfix-<id>: an apt run can take minutes)
  pkg_pin      pin TapTap's hotfix key the first time TapTap names it (never re-pinned silently)
  pkg_status   the package report (what failed, what TapTap sent)
  netguard_status / netguard_events   what Net Guard saw and did

  mt_reach_add / mt_reach_del
               reach a MikroTik found by discovery whose address is not on any of the box's networks (a factory
               router at 192.168.88.1 plugged into a box port): a temporary second address in its network on that
               port, removed by itself after at most 15 minutes — what WinBox does with its MAC connection, done
               with plain IP so SSH works.
"""
import ipaddress
import json
import os
import re
import subprocess
import threading
import time

APP = "/opt/easyhotspot"
PKG = os.path.join(APP, "packaging", "ehs-pkg.py")
NETGUARD = os.path.join(APP, "packaging", "ehs-netguard.py")
HOTFIX_DIR = "/run/ehs-hotfix"
ID_RE = re.compile(r"^[A-Za-z0-9\-]{6,40}$")
ACK_RE = re.compile(r"^[A-Za-z0-9\-]{6,40}(:[a-z_]{1,12})?$")   # "<id>:<state TapTap has>"
IFACE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,15}$")
REPORT = "/var/lib/easyhotspot/pkg-report.json"
NET_EVENTS = "/var/lib/easyhotspot/netguard-events.jsonl"
NET_STATE = "/run/ehs-netguard/state.json"
REACH_TTL = 900
_reach_lock = threading.Lock()


def _dry(self):
    from agent.core import RecordingRunner
    return isinstance(self.runner, RecordingRunner)


def _aid(self):
    try:
        return (self.cmd_appliance_identity() or {}).get("appliance_id", "")
    except Exception:                                    # noqa: BLE001
        return ""


# ───────────────────────────────────────────────────────── packages
def cmd_pkg_hotfix(self, hotfix):
    if not isinstance(hotfix, dict) or not ID_RE.match(str(hotfix.get("id", ""))):
        raise ValueError("not a hotfix")
    if len(json.dumps(hotfix)) > 64 * 1024:
        raise ValueError("hotfix too large")
    hid = hotfix["id"]
    if _dry(self):
        return {"started": False, "dry": True}
    os.makedirs(HOTFIX_DIR, mode=0o700, exist_ok=True)
    path = os.path.join(HOTFIX_DIR, f"{hid}.json")
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(hotfix, f)
    unit = f"ehs-hotfix-{hid.lower()}"
    st = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True).stdout.strip()
    if st in ("active", "activating"):
        return {"started": False, "running": True}
    p = subprocess.run(["systemd-run", "--unit", unit, "--collect", "--quiet", "-p", "TimeoutStartSec=4h",
                        "/usr/bin/python3", "-I", PKG, "hotfix", path, "--aid", _aid(self)],
                       capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError(f"could not start the hotfix: {(p.stderr or p.stdout).strip()[-200:]}")
    return {"started": True, "unit": unit}


def cmd_pkg_pin(self, key):
    key = str(key or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("bad key")
    if _dry(self):
        return {"pinned": False, "dry": True}
    p = subprocess.run(["/usr/bin/python3", "-I", PKG, "pin", key], capture_output=True, text=True, timeout=30)
    return {"pinned": p.returncode == 0}


def cmd_pkg_reported(self, ids):
    ids = [str(i) for i in (ids or []) if ACK_RE.match(str(i))][:60]
    if ids and not _dry(self):
        subprocess.run(["/usr/bin/python3", "-I", PKG, "reported"] + ids, capture_output=True, timeout=30)
    return {"ok": True}


def cmd_pkg_status(self):
    try:
        with open(REPORT) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def cmd_netguard_status(self):
    out = {}
    try:
        with open(NET_STATE) as f:
            out = json.load(f)
    except (OSError, ValueError):
        pass
    out.pop("svc_tries", None)
    return out


def cmd_netguard_events(self, since=0):
    rows = []
    try:
        with open(NET_EVENTS) as f:
            for line in f.read().splitlines()[-200:]:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("at", 0) > float(since or 0):
                    rows.append(e)
    except OSError:
        pass
    return rows[-50:]


# ───────────────────────────────────────────────────────── reaching a MikroTik outside the box's networks
def _addr_in_use(self, dev, ips):
    try:
        from engine import l2probe
        return l2probe.arp_scan(dev, ips) or {}
    except Exception:                                    # noqa: BLE001
        return {}


def cmd_mt_reach_add(self, iface, router_ip, prefix=24, ttl=REACH_TTL):
    """A temporary address for the box in the router's network, on the port the router was heard on."""
    if not IFACE_RE.match(str(iface or "")) or not os.path.isdir(f"/sys/class/net/{iface}"):
        raise ValueError("unknown port")
    rip = ipaddress.IPv4Address(str(router_ip))
    prefix = max(16, min(int(prefix or 24), 30))
    net = ipaddress.IPv4Network(f"{rip}/{prefix}", strict=False)
    if rip.is_loopback or rip.is_multicast or rip.is_unspecified:
        raise ValueError("not a router address")
    # a network the box already has: nothing to add
    rc = subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True).stdout
    for d in json.loads(rc or "[]"):
        for a in d.get("addr_info", []):
            if rip in ipaddress.IPv4Network(f"{a['local']}/{a['prefixlen']}", strict=False):
                return {"added": False, "already": True, "via": d.get("ifname"), "ip": a["local"]}
    cands = [str(h) for h in list(net.hosts())[::-1][:24] if h != rip]
    if _dry(self):
        return {"added": False, "dry": True, "ip": cands[0]}
    used = _addr_in_use(self, iface, cands)
    pick = next((c for c in cands if c not in used), None)
    if not pick:
        raise RuntimeError("every address the box would borrow in that network answers already")
    with _reach_lock:
        p = subprocess.run(["ip", "addr", "add", f"{pick}/{prefix}", "dev", iface, "valid_lft", str(int(ttl)),
                            "preferred_lft", "0"], capture_output=True, text=True)
        if p.returncode != 0 and "File exists" not in p.stderr:
            raise RuntimeError(p.stderr.strip()[-200:])
        reach = self.state.setdefault("mt_reach", {})
        reach[f"{iface}/{pick}"] = {"iface": iface, "ip": pick, "prefix": prefix, "until": time.time() + ttl}
    t = threading.Timer(min(int(ttl), REACH_TTL), lambda: cmd_mt_reach_del(self, iface, pick, prefix))
    t.daemon = True
    t.start()
    return {"added": True, "ip": pick, "prefix": prefix, "iface": iface, "until": int(time.time() + ttl)}


def cmd_mt_reach_del(self, iface, ip, prefix=24):
    if not IFACE_RE.match(str(iface or "")):
        raise ValueError("unknown port")
    ip = str(ipaddress.IPv4Address(str(ip)))
    with _reach_lock:
        reach = self.state.setdefault("mt_reach", {})
        key = f"{iface}/{ip}"
        info = reach.pop(key, None)
        if info is None:
            return {"removed": False}                    # only addresses this command added
        if not _dry(self):
            subprocess.run(["ip", "addr", "del", f"{ip}/{info.get('prefix', prefix)}", "dev", iface],
                           capture_output=True)
    return {"removed": True}


# ───────────────────────────────────────────────────────── appliance mode
TAKEOVER = os.path.join(APP, "packaging", "ehs-takeover.sh")
TAKEOVER_DIR = "/var/lib/easyhotspot/takeover"


def cmd_appliance_status(self):
    def rd(p):
        try:
            return open(p).read().strip()
        except OSError:
            return ""
    report = {}
    try:
        report = json.loads(rd(os.path.join(TAKEOVER_DIR, "report.json")) or "{}")
    except ValueError:
        pass
    dms = [d for d in ("gdm3", "gdm", "lightdm", "sddm", "lxdm", "xdm") if subprocess.run(
        ["systemctl", "is-active", "--quiet", d]).returncode == 0]
    return {"policy": rd("/etc/easyhotspot/appliance") or "full", "state": rd(os.path.join(TAKEOVER_DIR, "state")),
            "pending": os.path.exists("/etc/easyhotspot/.takeover-pending"), "report": report, "login_screens": dms}


def cmd_appliance(self, action):
    """remove: only the EasyHotSpot console on the screen (the desktop goes — now, or at the next start when someone
    uses it); restore: the desktop back. Long: runs as its own systemd unit."""
    if action not in ("remove", "restore"):
        raise ValueError("remove or restore")
    if _dry(self):
        return {"started": False, "dry": True}
    st = subprocess.run(["systemctl", "is-active", "ehs-appliance"], capture_output=True, text=True).stdout.strip()
    if st in ("active", "activating"):
        return {"started": False, "running": True}
    p = subprocess.run(["systemd-run", "--unit", "ehs-appliance", "--collect", "--quiet", "/bin/bash", TAKEOVER,
                        "prepare" if action == "remove" else "restore"], capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[-200:])
    return {"started": True}


COMMANDS = {k: v for k, v in dict(globals()).items() if k.startswith("cmd_")}
LOCK_FREE = {"pkg_status", "netguard_status", "netguard_events", "pkg_reported", "mt_reach_del", "appliance_status"}
OWN = {"pkg_hotfix": "pkg", "pkg_pin": "pkg", "mt_reach_add": "mt-reach", "appliance": "appliance"}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
