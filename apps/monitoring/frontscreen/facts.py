"""What the front screen shows, read from the box's own records.

Three rules. It never says "online" or "up to date" when nobody checked lately: then it says so. It shows no
customer names, no addresses, no codes and no text of an alert, because anyone in the room can read it. And one
part that cannot be read (no graphics card, database restarting) never takes the rest away.
"""
import collections
import datetime
import logging
import os
import socket
import subprocess
import time

import psutil
from django.utils import timezone

log = logging.getLogger("ehs.screen")
WAN_FRESH = datetime.timedelta(minutes=5)      # an older measurement says nothing about now
CHECK_FRESH = datetime.timedelta(days=2)       # "up to date" needs a check that is not older than this
ALERT_FRESH = datetime.timedelta(days=1)
SMI = ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
       "--format=csv,noheader,nounits"]


def ago(when, now=None):
    """'just now', '12 min ago', '3 h ago', '4 days ago'"""
    s = max(0, ((now or timezone.now()) - when).total_seconds())
    if s < 90:
        return "just now"
    if s < 5400:
        return f"{round(s / 60)} min ago"
    if s < 36 * 3600:
        return f"{round(s / 3600)} h ago"
    return f"{round(s / 86400)} days ago"


# ---------------------------------------------------------------- the machine
def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):            # "[N/A]" for what this card cannot measure
        return None


def gpu(run=subprocess.run):
    """The NVIDIA card, or None: no card, no driver, or a driver that does not answer."""
    try:
        out = run(SMI, capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode or not out.stdout.strip():
        return None
    p = [x.strip() for x in out.stdout.strip().splitlines()[0].split(",")]
    if len(p) < 6:
        return None
    used, total = _num(p[2]), _num(p[3])
    return {"name": p[0].replace("NVIDIA ", "").replace(" Generation", ""), "load": _num(p[1]),
            "mem": 100 * used / total if used is not None and total else None,
            "mem_gb": used / 1024 if used is not None else None, "mem_total": total / 1024 if total else None,
            "temp": _num(p[4]), "watt": _num(p[5])}


def cpu_temp():
    try:
        t = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        return None
    for name in ("k10temp", "coretemp", "zenpower", "cpu_thermal"):
        vals = [x.current for x in t.get(name, []) if x.current]
        if vals:
            return max(vals)
    return None


def by_core(threads, cores):
    """A processor with two threads a core: one bar for each real core (Linux lists the second threads after)."""
    if cores and len(threads) == 2 * cores:
        return [max(threads[i], threads[i + cores]) for i in range(cores)]
    return list(threads)


class Machine:
    """Processor, memory, disk, graphics card and the traffic of the internet ports, measured here."""

    def __init__(self, keep=120):
        self.net, self.gpu, self.gpu_at = None, None, 0
        self.down, self.up = collections.deque(maxlen=keep), collections.deque(maxlen=keep)
        psutil.cpu_percent(percpu=True)        # the first answer is always 0: ask once now

    def read(self, ports=()):
        now, c = time.monotonic(), psutil.cpu_percent(percpu=True)
        m, d = psutil.virtual_memory(), psutil.disk_usage("/")
        if not self.gpu_at or now - self.gpu_at > 5:
            self.gpu, self.gpu_at = gpu(), now
        io = psutil.net_io_counters(pernic=True)
        rx, tx = (sum(getattr(io[p], k) for p in ports if p in io) for k in ("bytes_recv", "bytes_sent"))
        if self.net and self.net[0] == tuple(ports):
            dt = max(.2, now - self.net[1])
            self.down.append(max(0, rx - self.net[2]) * 8 / dt)
            self.up.append(max(0, tx - self.net[3]) * 8 / dt)
        self.net = (tuple(ports), now, rx, tx)
        return {"cores": by_core(c, psutil.cpu_count(logical=False)), "cpu": sum(c) / max(1, len(c)),
                "cpu_temp": cpu_temp(), "mem": m.percent, "mem_gb": (m.total - m.available) / 2**30,
                "mem_total": m.total / 2**30, "disk": d.percent, "disk_gb": d.used / 1e9, "disk_total": d.total / 1e9,
                "gpu": self.gpu, "down": list(self.down), "up": list(self.up),
                "running": time.time() - psutil.boot_time()}


# ---------------------------------------------------------------- the box
def internet(now=None):
    from apps.network.models import WanLink
    now = now or timezone.now()
    lines = [{"name": w.name, "port": w.iface, "up": bool(w.is_up) if now - w.updated < WAN_FRESH else None,
              "rtt": w.last_rtt if now - w.updated < WAN_FRESH else None}
             for w in WanLink.objects.filter(enabled=True).order_by("priority", "name")]
    known = [x for x in lines if x["up"] is not None]
    up = [x for x in known if x["up"]]
    if not lines:
        state, text = "unknown", "No internet line set up"
    elif not known:
        state, text = "unknown", "Internet not measured"
    elif not up:
        state, text = "down", "Internet is down"
    elif len(up) < len(lines):
        state, text = "part", f"Online, {len(up)} of {len(lines)} lines"
    else:
        state, text = "up", "Online"
    return {"state": state, "text": text, "lines": lines}


def updates(now=None):
    from apps.updates import services
    from apps.updates.models import Release, UpdateSettings
    now, st, s = now or timezone.now(), services.updater_status() or {}, UpdateSettings.get()
    if st.get("state") in ("running", "rebooting") and st.get("action") in ("install", "rollback", "verify"):
        ph = st.get("phases") or []
        return {"state": "installing", "text": "Going back" if st["action"] == "rollback" else "Updating",
                "small": (ph[-1].get("label") or "") if ph else "Starting", "step": len(ph)}
    if services.recalled():
        return {"state": "behind", "text": "Update needed", "small": "this version was called back"}
    rel = Release.objects.order_by("-created").first()
    if rel and rel.status in ("staged", "available", "staging", "failed", "rolled_back"):
        small = {"staged": "downloaded, ready to install", "staging": "downloading", "available": "not downloaded yet",
                 "failed": "it did not finish", "rolled_back": "it was taken back"}[rel.status]
        bad = rel.status in ("failed", "rolled_back")
        return {"state": "failed" if bad else "behind", "small": small,
                "text": "Look at the last update" if bad else "Security update waiting" if rel.urgency == "security"
                else "Update waiting"}
    if not s.last_check or now - s.last_check > CHECK_FRESH or s.last_error:
        return {"state": "unknown", "text": "Updates not checked",
                "small": f"last look {ago(s.last_check, now)}" if s.last_check else "never looked"}
    return {"state": "ok", "text": "Up to date", "small": f"checked {ago(s.last_check, now)}"}


def box(now=None):
    """Everything from the database. Raises when the database is away: the screen then shows 'starting'."""
    from apps.hotspot.models import Session
    from apps.monitoring.models import Alert
    now = now or timezone.now()
    new = Alert.objects.filter(acknowledged=False, created__gte=now - ALERT_FRESH)
    return {"internet": internet(now), "updates": updates(now), "people": Session.objects.filter(status="active").count(),
            "critical": new.filter(level="critical").count(), "warnings": new.filter(level="warning").count()}


def verdict(f):
    """One headline, one colour and one face for all of it. The worst thing wins."""
    b, m = f.get("box"), f["machine"]
    if not b:
        return {"tone": "blue", "head": "Starting", "why": "The box will be with you soon", "face": "think"}
    net, up = b["internet"]["state"], b["updates"]["state"]
    hot = max([t for t in (m["cpu_temp"], (m["gpu"] or {}).get("temp")) if t] or [0])
    if net == "down":
        return {"tone": "red", "head": "No internet", "why": "Look at the cable and the router", "face": "worried"}
    if up == "installing":
        return {"tone": "blue", "head": b["updates"]["text"], "why": b["updates"]["small"], "face": "think"}
    if hot >= 92:
        return {"tone": "red", "head": "Too hot", "why": "Clean the filter behind the green grille", "face": "worried"}
    if m["disk"] >= 95:
        return {"tone": "red", "head": "Disk is full", "why": "Make room on the Files page", "face": "worried"}
    if b["critical"]:
        return {"tone": "red", "head": "Needs you now", "why": "Open the Alerts page", "face": "worried"}
    if net == "part":
        return {"tone": "amber", "head": "One line is down", "why": "The other one carries everybody", "face": "worried"}
    if up == "failed":
        return {"tone": "amber", "head": "Look at Updates", "why": b["updates"]["small"].capitalize(), "face": "worried"}
    if hot >= 85 or m["disk"] >= 88:
        return {"tone": "amber", "head": "Look at me today", "face": "worried",
                "why": "Getting hot: clean the filter" if hot >= 85 else "The disk is nearly full"}
    if b["warnings"]:
        return {"tone": "amber", "head": "Look at me today", "why": "Open the Alerts page", "face": "worried"}
    if net == "unknown" or up == "unknown":
        return {"tone": "amber", "head": "Check on me", "face": "think",
                "why": b["internet"]["text"] if net == "unknown" else b["updates"]["text"]}
    if up == "behind":
        return {"tone": "blue", "head": "All is well", "why": "An update is waiting", "face": "happy"}
    return {"tone": "green", "head": "All is well", "why": "", "face": "happy"}


def demo(kind="well"):
    """Made-up facts, to look at the screen without a box."""
    import math
    wave = [abs(math.sin(i / 9) * .6 + math.sin(i / 3.7) * .3) for i in range(120)]
    cores = [38, 12, 55, 21, 9, 44, 63, 17, 30, 8, 26, 71, 15, 33, 19, 48]
    f = {"name": "banjul-hotel", "clock": "14:26", "night": False,
         "machine": {"cores": cores, "cpu": 32, "cpu_temp": 58, "mem": 46, "mem_gb": 14.3, "mem_total": 31.0, "disk": 27,
                     "disk_gb": 259, "disk_total": 960, "running": 12 * 86400,
                     "gpu": {"name": "RTX PRO 2000 Blackwell", "load": 41, "mem": 58, "mem_gb": 9.3, "mem_total": 16,
                             "temp": 61, "watt": 46},
                     "down": [w * 240e6 for w in wave], "up": [w * 60e6 + 4e6 for w in wave[::-1]]},
         "box": {"internet": {"state": "up", "text": "Online", "lines": [{"name": "fibre", "up": True, "rtt": 18, "port": "a"},
                                                                         {"name": "lte", "up": True, "rtt": 46, "port": "b"}]},
                 "updates": {"state": "ok", "text": "Up to date", "small": "checked 12 min ago"},
                 "people": 128, "critical": 0, "warnings": 0}}
    if kind == "down":
        f["box"]["internet"] = {"state": "down", "text": "Internet is down",
                                "lines": [{"name": "fibre", "up": False, "rtt": None, "port": "a"}]}
    elif kind == "updating":
        f["box"]["updates"] = {"state": "installing", "text": "Updating", "small": "Installing Python packages", "step": 6}
    elif kind == "night":
        f["night"], f["clock"] = True, "02:10"
    elif kind == "starting":
        f["box"] = None
    elif kind == "nogpu":
        f["machine"]["gpu"] = None
    elif kind == "unknown":
        f["box"]["updates"] = {"state": "unknown", "text": "Updates not checked", "small": "last look 4 days ago"}
    return f


def hostname():
    return (os.environ.get("EHS_SCREEN_NAME") or socket.gethostname().split(".")[0])[:26]
