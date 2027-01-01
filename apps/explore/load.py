"""Who uses the processor and the memory: now, at any minute of the last two days, and at the busy moments of the last
90 days.

Read from /proc as the ordinary user of the box. A program is known by its service (its cgroup), its container or its
name. Its command line is never kept: passwords sometimes stand there."""
import datetime
import logging
import os
import re
import time

import psutil
from django.core.cache import cache
from django.utils import timezone

from .models import LoadHour, LoadMoment

log = logging.getLogger("ehs.explore")
SNAP, SPIKE, TOLD = "explore:snap", "explore:spike", "explore:spiketold"
BUSY, FULL = 85, 92                            # % from which Easy says something: processor, memory
SHORT = "short"                                # programs that began and ended between two looks
# service → (name, page)
KNOWN = {
    "ehs-ollama": ("Local AI", "/ai/local/"), "ehs-ai-worker": ("AI assistant", "/ai/"), "ehs-web": ("This website", ""),
    "ehs-worker": ("Background jobs", ""), "ehs-worker-fast": ("Hotspot accounting", "/hotspot/sessions/"), "ehs-beat": ("Job clock", ""),
    "ehs-agent": ("The box's agent", "/system/health/"), "postgresql": ("Database", ""), "redis-server": ("Short memory (Redis)", ""),
    "nginx": ("Web server", ""), "dnsmasq": ("Addresses & names (dnsmasq)", "/network/address/"), "ehs-suricata": ("Attack detection", "/security/ids/"),
    "ehs-secd": ("Shield", "/security/"), "ehs-honeypot": ("Honeypot", "/security/honeypot/"), "ehs-nvr": ("Camera recorder", "/cctv/"),
    "ehs-radius": ("Router logins (RADIUS)", "/mikrotik/log/"), "ehs-rosapi": ("TapTap connection", "/taptap/"), "ehs-proxy": ("Proxy & cache", "/proxy/"),
    "ehs-cdn": ("TapTap CDN", "/cdn/"), "ehs-iot": ("Sensors & doors", "/iot/"), "ehs-fleet": ("Vehicle fleet", "/fleet/"), "ehs-lab": ("Lab", "/lab/"), "ehs-team": ("Team of boxes", "/team/"),
    "ehs-printd": ("Print server", "/printing/"), "cups": ("Print server", "/printing/"), "ehs-screen": ("Front screen", ""), "ehs-share": ("Web apps' addresses", "/docker/"), "ehs-line": ("EHS Chat", "/files/chat/"), "ehs-scribe": ("Meeting Notes", "/files/meetings/"),
    "docker": ("Docker engine", "/docker/"), "containerd": ("Docker engine", "/docker/"), "asterisk": ("Phone calls", "/talk/"),
    "clamav-daemon": ("Virus scanner", "/security/malware/"), "clamav-freshclam": ("Virus scanner", "/security/malware/"), "apt-daily": ("System updates", "/system/updates/"),
    "apt-daily-upgrade": ("System updates", "/system/updates/"), "unattended-upgrades": ("System updates", "/system/updates/"), "ssh": ("Remote sign-in (SSH)", ""),
    "getty@tty1": ("The box's monitor", "/system/console/"), "systemd-journald": ("System log", "/system/errors/"), "libvirtd": ("Virtual machines", "/vm/"),
    "kernel": ("Linux itself", ""), SHORT: ("Short jobs that ended again", ""),
}


def label(key):
    """(name, page) of a key as it is stored."""
    if key in KNOWN:
        return KNOWN[key]
    if key.startswith("app:"):
        return key[4:], f"/docker/apps/{key[4:]}/"
    if key.startswith("box:"):
        return key[4:] + " (container)", "/docker/containers/"
    if key.startswith("vm:"):
        return key[3:] + " (virtual machine)", "/vm/"
    if key.startswith("user:"):
        return "Someone signed in (" + key[5:] + ")", ""
    return key.replace("ehs-", "EasyHotSpot "), ""


def _names():
    """{first 12 letters of a container's id: its key}, through the agent, looked up again every few minutes."""
    def look():
        try:
            from apps.core.modules import is_enabled
            if not is_enabled("docker"):
                return {}
            from apps.docker.services import engine
            return {str(c.get("id", ""))[:12]: ("app:" + c["app"]) if c.get("app") else ("box:" + c["name"])
                    for c in engine.call("docker_ps", timeout=15).get("containers", []) if c.get("id")}
        except Exception:                                  # noqa: BLE001 — then it is called by its id
            return {}
    return cache.get_or_set("explore:containers", look, 240)


def _key(pid, name):
    """Which service, container or program a process belongs to."""
    try:
        with open(f"/proc/{pid}/cgroup") as f:
            path = f.read().strip().rsplit(":", 1)[-1]
    except OSError:
        path = ""
    m = re.search(r"docker[-/]([0-9a-f]{12})", path)
    if m:
        return _names().get(m[1], "box:" + m[1])
    if "ehsvm" in path or name.startswith(("qemu-system", "qemu-kvm")):
        m = re.search(r"ehsvm[@-]([\w-]+?)\.(?:service|scope)", path)
        return "vm:" + (m[1] if m else "virtual machine")
    m = re.search(r"/([^/]+)\.service(?:/|$)", path)
    if m and not m[1].startswith("user@"):
        s = m[1].replace("\\x2d", "-")
        return "postgresql" if s.startswith("postgresql") else s[:40]
    if re.search(r"session-\w+\.scope", path):
        return "user:" + re.sub(r"[^\w.+-]", "", name)[:24]
    return re.sub(r"[^\w.+@-]", "", name)[:40] or "kernel"


def look():
    """Every program's processor time so far: {"t", "busy", "all", "p": {pid: (began, seconds)}}"""
    c = psutil.cpu_times()
    # guest time is in user time already; waiting for the disk is idle time for the processor
    whole = sum(c) - getattr(c, "guest", 0) - getattr(c, "guest_nice", 0)
    out = {"t": time.time(), "all": whole, "busy": whole - c.idle - getattr(c, "iowait", 0), "p": {}}
    for pid in psutil.pids():
        try:
            with open(f"/proc/{pid}/stat") as f:
                s = f.read()
            a = s[s.rindex(")") + 2:].split()
            out["p"][pid] = (int(a[19]), (int(a[11]) + int(a[12])) / TICKS, a[1] == "2" or pid == 2, s[s.index("(") + 1:s.rindex(")")])
        except (OSError, ValueError, IndexError):
            continue
    return out


TICKS = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


def _rss(pid):
    """MB that are this process's own: what it shares with others (the database's big buffer) counts once, not 30 times."""
    try:
        with open(f"/proc/{pid}/statm") as f:
            a = f.read().split()
        return max(0, int(a[1]) - int(a[2])) * PAGE / 1048576
    except (OSError, ValueError, IndexError):
        return 0


def between(a, b, most=8):
    """What ran between two looks: (processor %, [[key, % of the whole box, MB], …])."""
    whole = max(.01, b["all"] - a["all"])
    cpu = max(0.0, min(100.0, 100 * (b["busy"] - a["busy"]) / whole))
    use, mem = {}, {}
    for pid, (began, sec, kern, name) in b["p"].items():
        was = a["p"].get(pid)
        d = sec - was[1] if was and was[0] == began else sec if was is None or was[0] != began else 0
        if not was and sec > b["t"] - a["t"] + 1:          # it ran before the first look and was only missed there
            d = 0
        mb = 0 if kern else _rss(pid)
        if d <= 0 and mb < 20:
            continue
        k = "kernel" if kern else _key(pid, name)
        use[k] = use.get(k, 0) + max(0, d)
        mem[k] = mem.get(k, 0) + mb
    pct = {k: 100 * v / whole for k, v in use.items()}
    rest = cpu - sum(pct.values())
    if rest > 8:
        pct[SHORT] = rest
    keep = {k for k, _ in sorted(pct.items(), key=lambda x: -x[1])[:most]} | {k for k, _ in sorted(mem.items(), key=lambda x: -x[1])[:most]}
    rows = [[k, round(pct.get(k, 0), 1), round(mem.get(k, 0))] for k in keep if pct.get(k, 0) >= .3 or mem.get(k, 0) >= 30]
    return round(cpu, 1), sorted(rows, key=lambda r: (-r[1], -r[2]))


def tick():
    """Every 30 seconds, with the other measurements (apps/monitoring/services.py)."""
    now, a = look(), cache.get(SNAP)
    cache.set(SNAP, now, 300)
    if not a or not 5 < now["t"] - a["t"] < 240:
        return None
    cpu, rows = between(a, now)
    mem = psutil.virtual_memory().percent
    m = LoadMoment.objects.create(ts=timezone.now(), cpu=cpu, mem=mem, busy=cpu >= BUSY or mem >= FULL, top=rows)
    if m.busy and rows:
        full = cpu < BUSY
        k, pct, mb = max(rows, key=lambda r: r[2]) if full else rows[0]
        cache.set(SPIKE, {"at": m.ts.timestamp(), "cpu": cpu, "mem": mem, "key": k, "pct": pct, "mb": mb, "full": full}, 180)
    return m


def spike(user):
    """For Easy: a busy moment he has not told this person about. The same program at most every half hour."""
    s = cache.get(SPIKE)
    if not s or not cache.add(f"{TOLD}:{user.pk}:{s['key']}:{s['full']}", 1, 1800):
        return None
    name, url = label(s["key"])
    at = datetime.datetime.fromtimestamp(s["at"], tz=timezone.get_current_timezone())
    if s["full"]:
        t = f"The memory is {s['mem']:.0f}% full. {name} holds the most: {gb(s['mb'])}."
    else:
        t = f"The processor just went to {s['cpu']:.0f}%. " + (f"It is {name}, with {s['pct']:.0f}% of it." if s["pct"] >= s["cpu"] * .4 else f"No single program does it; the busiest is {name} with {s['pct']:.0f}%.")
    return {"text": t, "mood": "worried", "links": ([[name[:30], url]] if url else []) + [["Show me", f"/explore/?q=what+used+the+processor+at+{at:%H:%M}"]]}


def gb(mb):
    return f"{mb / 1024:.1f} GB" if mb >= 1000 else f"{mb:.0f} MB"


def now(seconds=1.2):
    """Right now, measured while you wait. → {"cpu", "mem", "rows"}"""
    def fresh():
        a = look()
        time.sleep(seconds)
        cpu, rows = between(a, look())
        return {"cpu": cpu, "mem": psutil.virtual_memory().percent, "rows": rows}
    return cache.get_or_set("explore:now", fresh, 4)


def at(when):
    """The moment nearest to a time, within ten minutes, else the hour it was in. → (moment or hour, exact?)"""
    w = datetime.timedelta(minutes=10)
    q = list(LoadMoment.objects.filter(ts__gte=when - w, ts__lte=when + w))
    if q:
        return min(q, key=lambda m: abs((m.ts - when).total_seconds())), True
    return LoadHour.objects.filter(hour__lte=when, hour__gt=when - datetime.timedelta(hours=1)).first(), False


def race(since, until, steps=120, most=8, what="cpu"):
    """The programs over time, for the race and the culprit chart: {"names", "urls", "v": {key: […]}, "cpu": […]}"""
    n, span = steps, (until - since).total_seconds() / steps
    t0, col = since.timestamp(), 1 if what == "cpu" else 2
    old = timezone.now() - since > datetime.timedelta(hours=47)
    rows = LoadHour.objects.filter(hour__gte=since - datetime.timedelta(hours=1), hour__lte=until).values_list("hour", "cpu", "top") if old \
        else LoadMoment.objects.filter(ts__gte=since, ts__lte=until).values_list("ts", "cpu", "top")
    if old:
        n = min(steps, max(2, round((until - since).total_seconds() / 3600)))
        span = (until - since).total_seconds() / n
    seen, cpu, v = [0] * n, [0.0] * n, {}
    for ts, c, top in rows.iterator(chunk_size=2000):
        i = min(n - 1, max(0, int((ts.timestamp() + (1800 if old else 0) - t0) / span)))
        seen[i] += 1
        cpu[i] += c
        for r in top:
            v.setdefault(r[0], [0.0] * n)[i] += r[col]
    top = sorted(v, key=lambda k: -sum(x / max(1, s) for x, s in zip(v[k], seen, strict=True)))[:most]
    peak = sorted(v, key=lambda k: -max(x / max(1, s) for x, s in zip(v[k], seen, strict=True)))[:4]
    keep = list(dict.fromkeys(top + peak))[:most + 3]
    return {"v": {k: [round(x / s, 1) if s else None for x, s in zip(v[k], seen, strict=True)] for k in keep},
            "names": {k: label(k)[0] for k in keep}, "urls": {k: label(k)[1] for k in keep},
            "cpu": [round(c / s, 1) if s else None for c, s in zip(cpu, seen, strict=True)]}


def busiest(since, until, most=6):
    """The busy moments, one for each quarter of an hour: [(when, cpu, name, %, page)]"""
    out = []
    for m in LoadMoment.objects.filter(ts__gte=since, ts__lte=until, cpu__gte=60).order_by("-cpu")[:400]:
        if m.top and all(abs((m.ts - o[0]).total_seconds()) > 900 for o in out):
            name, url = label(m.top[0][0])
            out.append((m.ts, m.cpu, name, m.top[0][1], url))
            if len(out) >= most:
                break
    return out


def rollup():
    """Every hour, with the other measurements: hours from moments, and old moments go."""
    now_, hour = timezone.now(), datetime.timedelta(hours=1)
    h = now_.replace(minute=0, second=0, microsecond=0)
    for start in (h - 2 * hour, h - hour, h):
        rows = list(LoadMoment.objects.filter(ts__gte=start, ts__lt=start + hour).values_list("cpu", "top"))
        if not rows:
            continue
        tot = {}
        for _c, top in rows:
            for k, c, m in top:
                t = tot.setdefault(k, [0, 0])
                t[0] += c
                t[1] += m
        top = sorted(([k, round(c / len(rows), 1), round(m / len(rows))] for k, (c, m) in tot.items()), key=lambda r: (-r[1], -r[2]))[:14]
        LoadHour.objects.update_or_create(hour=start, defaults={"cpu": round(sum(r[0] for r in rows) / len(rows), 1), "top": top})
    LoadMoment.objects.filter(ts__lt=now_ - 48 * hour, busy=False).delete()
    LoadMoment.objects.filter(ts__lt=now_ - datetime.timedelta(days=90)).delete()
    LoadHour.objects.filter(hour__lt=now_ - datetime.timedelta(days=400)).delete()
