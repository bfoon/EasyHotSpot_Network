"""
Network discovery: ARP/neighbour table, active ping sweep, MikroTik MNDP,
LLDP (via lldpd) — merged into the Device inventory.  Also builds the
topology graph and suggests the chain order for daisy-chained radios.
"""
import concurrent.futures
import ipaddress
import logging
import re
import shutil
import socket
import struct
import subprocess
import time

from django.utils import timezone

from agent import client as agent

from ..models import Device, DeviceEvent, DevicePing
from .oui import guess_kind, vendor

log = logging.getLogger("ehs.discovery")
RTT_RE = re.compile(r"= [\d.]+/([\d.]+)/")
LOSS_RE = re.compile(r"(\d+(?:\.\d+)?)% packet loss")


# ------------------------------------------------------------------ ping
def ping(ip, count=2, timeout=1):
    try:
        out = subprocess.run(["ping", "-n", "-q", "-c", str(count), "-W", str(timeout), ip],
                             capture_output=True, text=True, timeout=count * timeout + 3).stdout
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None, 100.0
    loss = float(LOSS_RE.search(out).group(1)) if LOSS_RE.search(out) else 100.0
    rtt = float(RTT_RE.search(out).group(1)) if RTT_RE.search(out) else None
    return rtt, loss


def fping_many(ips, count=3):
    """{ip: (rtt, loss)} — uses fping when installed (one process for hundreds of hosts)."""
    ips = [i for i in ips if i]
    if not ips:
        return {}
    if shutil.which("fping"):
        res = subprocess.run(["fping", "-q", "-C", str(count), "-t", "500", "-p", "50", *ips],
                             capture_output=True, text=True, timeout=60)
        out = {}
        for line in res.stderr.splitlines():
            ip, _, vals = line.partition(":")
            vals = vals.split()
            ok = [float(v) for v in vals if v != "-"]
            out[ip.strip()] = (round(sum(ok) / len(ok), 1) if ok else None,
                               100.0 * (len(vals) - len(ok)) / max(len(vals), 1))
        return out
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        return dict(zip(ips, ex.map(ping, ips)))


# ----------------------------------------------------------------- MNDP
def mndp_scan(timeout=3.0):
    """MikroTik Neighbour Discovery: broadcast a request, parse TLV replies."""
    found = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", 5678))
        s.settimeout(0.5)
        s.sendto(b"\x00\x00\x00\x00", ("255.255.255.255", 5678))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, (ip, _) = s.recvfrom(2048)
            except socket.timeout:
                continue
            if len(data) <= 4:
                continue
            info, i = {"ip": ip}, 4
            while i + 4 <= len(data):
                t, ln = struct.unpack(">HH", data[i:i + 4])
                v = data[i + 4:i + 4 + ln]
                i += 4 + ln
                if t == 1 and ln == 6:
                    info["mac"] = ":".join(f"{b:02x}" for b in v)
                elif t == 5:
                    info["identity"] = v.decode(errors="ignore")
                elif t == 7:
                    info["version"] = v.decode(errors="ignore")
                elif t == 8:
                    info["platform"] = v.decode(errors="ignore")
                elif t == 12:
                    info["board"] = v.decode(errors="ignore")
                elif t == 16:
                    info["interface"] = v.decode(errors="ignore")
            found[info.get("mac") or ip] = info
    except OSError as exc:
        log.info("MNDP scan unavailable: %s", exc)
    finally:
        s.close()
    return list(found.values())


# ----------------------------------------------------------- discovery
def _upsert(ip=None, mac=None, **extra):
    dev = None
    if mac:
        dev = Device.objects.filter(mac=mac.lower()).first()
    if not dev and ip:
        dev = Device.objects.filter(ip=ip).first()
    created = dev is None
    if created:
        vend = vendor(mac)
        dev = Device(name=extra.pop("name", None) or (f"{vend or 'Device'} {ip}"), ip=ip, mac=mac or "",
                     vendor=vend, kind=extra.pop("kind", None) or guess_kind(vend), discovered=True,
                     monitor=guess_kind(vend) not in ("client",))
    for k, v in extra.items():
        if v and not getattr(dev, k, None):
            setattr(dev, k, v)
    if ip and dev.ip != ip and not created:
        DeviceEvent.objects.create(device=dev, kind="ip-change", message=f"IP changed {dev.ip} → {ip}")
        dev.ip = ip
    dev.last_seen = timezone.now()
    dev.save()
    if created:
        DeviceEvent.objects.create(device=dev, kind="new", message=f"Discovered {dev.vendor or 'device'} at {ip}")
    return dev, created


def passive_discovery(include_clients=False):
    """Cheap: ARP table + MNDP + LLDP. Runs every few minutes."""
    from apps.hotspot.models import Session
    hotspot_macs = set(Session.objects.filter(status="active").values_list("mac", flat=True))
    new = 0
    try:
        neigh = agent.call("neighbors") or []
    except agent.AgentError:
        neigh = []
    for n in neigh:
        if n["mac"] in hotspot_macs and not include_clients:
            continue
        vend = vendor(n["mac"])
        if guess_kind(vend) == "client" and not include_clients:
            continue
        _, c = _upsert(ip=n["ip"], mac=n["mac"])
        new += c
    for m in mndp_scan():
        _, c = _upsert(ip=m.get("ip"), mac=m.get("mac"), name=m.get("identity"), kind="router", vendor="MikroTik",
                       model=m.get("board") or m.get("platform", ""), firmware=m.get("version", ""))
        new += c
    try:
        lldp = agent.call("lldp") or {}
        for iface in (lldp.get("lldp", [{}])[0].get("interface", []) if lldp.get("lldp") else []):
            ch = (iface.get("chassis") or [{}])[0]
            name = (ch.get("name") or [{}])[0].get("value")
            mgmt = (ch.get("mgmt-ip") or [{}])[0].get("value")
            if mgmt:
                gw = gateway_device()
                d, c = _upsert(ip=mgmt, name=name, kind="switch")
                if not d.parent_id and d != gw:
                    d.parent, d.uplink_port = gw, iface.get("name", "")
                    d.save(update_fields=["parent", "uplink_port"])
                new += c
    except agent.AgentError:
        pass
    return new


def active_sweep(cidr, include_clients=False):
    net = ipaddress.IPv4Network(cidr, strict=False)
    if net.num_addresses > 4096:
        raise ValueError("Sweep at most a /20 at a time")
    results = fping_many([str(h) for h in net.hosts()], count=1)
    alive = [ip for ip, (rtt, loss) in results.items() if rtt is not None]
    passive_discovery(include_clients=include_clients)
    return alive


def gateway_device():
    from apps.core.models import ApplianceSettings
    gw = Device.objects.filter(kind="gateway").first()
    if not gw:
        gw = Device.objects.create(name=ApplianceSettings.get().hostname, kind="gateway", vendor="EasyHotSpot",
                                   model="Linux appliance", monitor=False, status="up")
    return gw


# ------------------------------------------------------------- monitor
def ping_all(now=None):
    from apps.monitoring.services import notify
    now = now or timezone.now()
    devs = list(Device.objects.filter(monitor=True).exclude(ip=None))
    res = fping_many([d.ip for d in devs])
    pings = []
    for d in devs:
        rtt, loss = res.get(d.ip, (None, 100.0))
        pings.append(DevicePing(device=d, ts=now, rtt=rtt, loss=loss))
        d.latency_ms, d.loss_pct = rtt, loss
        if rtt is None:
            d.fail_count += 1
            if d.fail_count >= 3 and d.status != "down":
                d.status, d.down_since = "down", now
                DeviceEvent.objects.create(device=d, kind="down", message="Stopped responding")
                if d.alert:
                    notify("critical", "device", f"{d.name} is DOWN", f"{d.ip} has not answered for 3 checks", 0)
        else:
            d.last_seen = now
            if d.status == "down" and d.alert:
                mins = int((now - d.down_since).total_seconds() // 60) if d.down_since else 0
                notify("info", "device", f"{d.name} is back UP", f"Was down {mins} min", 0)
                DeviceEvent.objects.create(device=d, kind="up", message=f"Back after {mins} min")
            d.status = "warn" if loss > 30 or rtt > 300 else "up"
            d.fail_count, d.down_since = 0, None
        d.save(update_fields=["latency_ms", "loss_pct", "status", "fail_count", "down_since", "last_seen"])
    DevicePing.objects.bulk_create(pings)
    return len(devs)


# ------------------------------------------------------------ topology
def topology_json():
    from apps.hotspot.models import Session
    from apps.network.models import Network, WanLink
    from ..models import Link
    gw = gateway_device()
    nodes, edges = [], []
    for w in WanLink.objects.filter(enabled=True):
        nodes.append({"id": f"wan-{w.name}", "label": w.name.upper(), "kind": "wan",
                      "status": "up" if w.is_up else "down", "detail": f"{w.iface} · {w.last_rtt or '-'} ms",
                      "fixed": True})
        edges.append({"from": f"wan-{w.name}", "to": str(gw.pk), "kind": "wan", "status": "up" if w.is_up else "down"})
    clients = {n.pk: Session.objects.filter(status="active", network=n).count() for n in Network.objects.all()}
    for d in Device.objects.exclude(kind="client").select_related("parent"):
        nodes.append({"id": str(d.pk), "label": d.name, "kind": d.kind, "status": d.status if d.kind != "gateway" else "up",
                      "ip": d.ip, "vendor": d.vendor, "model": d.model, "latency": d.latency_ms,
                      "x": d.pos_x, "y": d.pos_y, "url": f"/devices/{d.pk}/view/",
                      "clients": sum(clients.values()) if d.kind == "gateway" else d.clients_now})
        parent = d.parent if d.parent_id else (gw if d.kind != "gateway" else None)
        if parent:
            edges.append({"from": str(parent.pk), "to": str(d.pk), "kind": d.uplink_kind,
                          "status": d.status, "label": d.uplink_port})
    for l in Link.objects.all():
        edges.append({"from": str(l.a_id), "to": str(l.b_id), "kind": l.kind, "label": l.label, "extra": True})
    return {"nodes": nodes, "edges": edges}


def suggest_chain():
    """Daisy-chained radios add latency per hop: propose each device's uplink as the closest
    device with lower median latency.  Returned as suggestions — the admin accepts them."""
    from statistics import median
    gw = gateway_device()
    devs = [d for d in Device.objects.filter(monitor=True).exclude(kind__in=["gateway", "client"]).exclude(ip=None)]
    med = {}
    for d in devs:
        vals = [p.rtt for p in d.pings.order_by("-ts")[:30] if p.rtt is not None]
        if vals:
            med[d.pk] = median(vals)
    ordered = sorted([d for d in devs if d.pk in med], key=lambda d: med[d.pk])
    out = []
    for i, d in enumerate(ordered):
        cands = [o for o in ordered[:i] if med[o.pk] < med[d.pk] - 0.3 and (not d.site_id or o.site_id == d.site_id)]
        parent = cands[-1] if cands else gw
        if d.parent_id != parent.pk:
            out.append({"device": d, "suggested": parent, "latency": med[d.pk]})
    return out
