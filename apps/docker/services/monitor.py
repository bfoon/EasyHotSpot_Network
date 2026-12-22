"""The server monitor: the box (CPU per core, memory, disks, network, temperature), every container, the services —
live for the page (a snapshot every few seconds), and a minute history for the charts (MetricSample, like the
box's other measurements: kept two days)."""
import os
import socket
import time

import psutil
from django.core.cache import cache
from django.utils import timezone

from .engine import DockerError, call

SKIP_FS = ("squashfs", "tmpfs", "devtmpfs", "overlay", "nsfs", "proc", "sysfs", "cgroup", "cgroup2", "autofs", "ramfs")
SKIP_IF = ("lo", "veth", "docker", "dk-", "br-", "ifb", "ehslab", "vlan")


def _rate(key, values, ttl=600):
    """Per-second rates from counters: {name: (a, b)} → {name: (a/s, b/s)}, from the last call (any worker)."""
    now = time.time()
    prev = cache.get(key) or {}
    cache.set(key, {"t": now, "v": values}, ttl)
    if not prev:
        return {k: (0.0, 0.0) for k in values}
    dt = max(0.5, now - prev["t"])
    out = {}
    for k, (a, b) in values.items():
        pa, pb = (prev["v"].get(k) or (a, b))
        out[k] = (max(0.0, (a - pa) / dt), max(0.0, (b - pb) / dt))
    return out


def host():
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    cores = psutil.cpu_percent(interval=0.3, percpu=True)
    try:
        temps = psutil.sensors_temperatures()
        temp = max((t.current for arr in temps.values() for t in arr if t.current), default=None)
    except (AttributeError, OSError):
        temp = None
    disks = []
    for p in psutil.disk_partitions(all=False):
        if p.fstype in SKIP_FS or p.mountpoint.startswith(("/snap", "/boot/efi", "/run", "/var/lib/docker/")):
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        disks.append({"mount": p.mountpoint, "device": os.path.basename(p.device), "fs": p.fstype, "used": u.used,
                      "total": u.total, "pct": u.percent})
    nics = {k: (v.bytes_recv, v.bytes_sent) for k, v in psutil.net_io_counters(pernic=True).items()
            if not k.startswith(SKIP_IF)}
    rates = _rate("docker:mon:net", nics)
    up = {k: v.isup for k, v in psutil.net_if_stats().items()}
    io = psutil.disk_io_counters()
    disk_rate = _rate("docker:mon:io", {"all": (io.read_bytes, io.write_bytes)} if io else {}).get("all", (0, 0))
    load = os.getloadavg()
    return {"cpu": round(sum(cores) / max(1, len(cores)), 1), "cores": [round(c) for c in cores], "ncpu": len(cores),
            "mem": {"used": vm.total - vm.available, "total": vm.total, "pct": vm.percent},
            "swap": {"used": sw.used, "total": sw.total, "pct": sw.percent},
            "load": [round(x, 2) for x in load], "temp": round(temp) if temp else None,
            "uptime": int(time.time() - psutil.boot_time()), "hostname": socket.gethostname(),
            "disks": disks, "disk_io": {"read": disk_rate[0], "write": disk_rate[1]},
            "net": sorted([{"dev": k, "rx": rates[k][0] * 8, "tx": rates[k][1] * 8, "up": up.get(k, False)} for k in nics],
                          key=lambda n: -(n["rx"] + n["tx"]))[:8],
            "procs": len(psutil.pids())}


def containers():
    """Every container with its live use, the app it belongs to, or the pipeline step it runs."""
    rows = cache.get("docker:mon:ps")
    if rows is None:
        try:
            rows = call("docker_ps", timeout=40).get("containers", [])
        except DockerError:
            rows = []
        cache.set("docker:mon:ps", rows, 6)
    stats = cache.get("docker:mon:stats")
    if stats is None:
        try:
            stats = {s["name"]: s for s in call("docker_stats", timeout=50).get("stats", [])}
        except DockerError:
            stats = {}
        cache.set("docker:mon:stats", stats, 4)
    rates = _rate("docker:mon:ctnet", {n: (s["rx"], s["tx"]) for n, s in stats.items()})
    out = []
    for r in rows:
        s = stats.get(r["name"]) or {}
        rx, tx = rates.get(r["name"], (0, 0))
        out.append({**r, "cpu": s.get("cpu", 0.0), "mem": s.get("mem", 0), "mem_limit": s.get("mem_limit", 0),
                    "mem_pct": s.get("mem_pct", 0.0), "rx": rx * 8, "tx": tx * 8, "pids": s.get("pids", 0)})
    out.sort(key=lambda c: (c["state"] != "running", c["app"] == "" and c["job"] == "", c["name"]))
    return out


def services():
    v = cache.get("docker:mon:svc")
    if v is None:
        try:
            v = call("docker_services", timeout=30).get("services", [])
        except DockerError:
            v = []
        cache.set("docker:mon:svc", v, 15)
    return v


def snapshot():
    from ..models import BuildHelper, WebApp
    from . import engine
    st = engine.status()
    ct = containers() if st.get("installed") and st.get("running") else []
    apps = []
    for a in WebApp.objects.all():
        mine = [c for c in ct if c["app"] == a.name]
        apps.append({"name": a.name, "title": a.title, "status": a.status, "health": a.health, "icon": a.icon,
                     "cpu": round(sum(c["cpu"] for c in mine), 1), "mem": sum(c["mem"] for c in mine),
                     "rx": sum(c["rx"] for c in mine), "tx": sum(c["tx"] for c in mine),
                     "parts": len(mine), "up": sum(1 for c in mine if c["state"] == "running")})
    cutoff = timezone.now() - timezone.timedelta(minutes=2)
    return {"at": timezone.now().isoformat(), "host": host(), "engine": st, "containers": ct, "apps": apps,
            "builds": [c for c in ct if c["job"]], "services": services(),
            "helpers": [{"name": h.name, "online": bool(h.last_seen and h.last_seen > cutoff), "busy": h.jobs.filter(status="running").exists()}
                        for h in BuildHelper.objects.filter(enabled=True)]}


def sample():
    """Every minute: each app's CPU and memory, and the pipeline steps', into the box's history (MetricSample)."""
    from apps.monitoring.models import MetricSample

    from ..models import WebApp
    from . import engine
    st = engine.status()
    if not (st.get("installed") and st.get("running")):
        return 0
    cache.delete("docker:mon:stats")
    ct = containers()
    now = timezone.now()
    rows = []
    for a in WebApp.objects.values_list("name", flat=True):
        mine = [c for c in ct if c["app"] == a]
        if mine:
            rows += [MetricSample(key=f"app:{a}:cpu", ts=now, value=sum(c["cpu"] for c in mine)),
                     MetricSample(key=f"app:{a}:mem", ts=now, value=sum(c["mem"] for c in mine) / 1048576)]
    builds = [c for c in ct if c["job"]]
    rows += [MetricSample(key="docker:builds:cpu", ts=now, value=sum(c["cpu"] for c in builds)),
             MetricSample(key="docker:all:cpu", ts=now, value=sum(c["cpu"] for c in ct)),
             MetricSample(key="docker:all:mem", ts=now, value=sum(c["mem"] for c in ct) / 1048576)]
    MetricSample.objects.bulk_create(rows)
    _alerts(ct)
    return len(rows)


def _alerts(ct):
    from apps.monitoring.services import notify
    for c in ct:
        if c["state"] == "restarting":
            notify("warning", "docker", f"{c['name']} keeps restarting", c.get("status", ""), dedupe_minutes=30)


def history(minutes=180):
    """The box's and Docker's minute history for the charts: {key: [[ts, value], …]}."""
    from apps.monitoring.models import MetricSample
    since = timezone.now() - timezone.timedelta(minutes=minutes)
    keys = ["cpu", "mem", "load", "temp", "docker:all:cpu", "docker:all:mem", "docker:builds:cpu"]
    out = {k: [] for k in keys}
    for k, ts, v in MetricSample.objects.filter(key__in=keys, ts__gte=since).order_by("ts").values_list("key", "ts", "value"):
        out[k].append([int(ts.timestamp() * 1000), round(v, 2)])
    return out
