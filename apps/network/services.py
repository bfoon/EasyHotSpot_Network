import ipaddress
import re
from pathlib import Path

import psutil
from django.db import transaction
from django.utils import timezone

LEASE_FILE = Path("/var/lib/misc/easyhotspot.leases")
SKIP = ("lo", "ifb", "veth", "docker", "br-", "vmn", "vmt", "vlan", "ppp", "wg", "tun", "tap", "virbr")


def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def detect_interfaces(sync=True):
    """Physical NICs on the box (+ whether they have link)."""
    from .models import Interface
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()
    found = []
    for name, st in sorted(stats.items()):
        if name.startswith(SKIP):
            continue
        mac = next((a.address for a in addrs.get(name, []) if a.family == psutil.AF_LINK), "")
        ipv4 = [a.address for a in addrs.get(name, []) if a.family == 2]
        driver = Path(f"/sys/class/net/{name}/device/driver")
        found.append({"name": name, "mac": mac.lower(), "up": st.isup, "speed": st.speed or 0, "ipv4": ipv4,
                      "driver": driver.resolve().name if driver.exists() else "",
                      "wireless": Path(f"/sys/class/net/{name}/wireless").exists()})
    if sync:
        seen = set()
        for f in found:
            seen.add(f["name"])
            Interface.objects.update_or_create(name=f["name"], defaults={
                "mac": f["mac"], "speed_mbps": f["speed"], "driver": f["driver"], "present": True})
        Interface.objects.exclude(name__in=seen).update(present=False)
    return found


def default_route_iface():
    for line in _read("/proc/net/route").splitlines()[1:]:
        parts = line.split()
        if len(parts) > 2 and parts[1] == "00000000":
            return parts[0]
    return None


def read_leases():
    rows = []
    for line in _read(LEASE_FILE).splitlines():
        p = line.split()
        if len(p) >= 4:
            exp = int(p[0])
            rows.append({"expires": timezone.datetime.fromtimestamp(exp, tz=timezone.get_current_timezone()) if exp else None,
                         "mac": p[1], "ip": p[2], "hostname": "" if p[3] == "*" else p[3]})
    return rows


@transaction.atomic
def quick_setup(*, business, wan_ifaces, hotspot_ifaces, lan_ifaces, hotspot_cidr, lan_cidr, starter_plans=True,
                wan_fixed=None, serve_dhcp=False, serve_dns=False):
    from apps.billing.models import PaymentGateway
    from apps.core.models import ApplianceSettings
    from apps.hotspot.models import Plan, PortalTheme, WalledGarden
    from .models import Bridge, Network, WanLink
    if not wan_ifaces:
        raise ValueError("Choose at least one WAN (internet) port.")
    if not hotspot_ifaces and not lan_ifaces:
        raise ValueError("Choose at least one hotspot or LAN port.")
    if set(wan_ifaces) & (set(hotspot_ifaces) | set(lan_ifaces)) or set(hotspot_ifaces) & set(lan_ifaces):
        raise ValueError("A port can only have one role.")
    for c in (hotspot_cidr, lan_cidr):
        ipaddress.IPv4Interface(c)
    s = ApplianceSettings.get()
    s.business_name = business or s.business_name
    s.hostname = re.sub(r"[^a-z0-9-]", "-", (business or "easyhotspot").lower())[:40].strip("-") or "easyhotspot"
    s.setup_complete = True
    s.save()
    for i, name in enumerate(wan_ifaces):
        WanLink.objects.get_or_create(iface=name, defaults={"name": f"wan{i + 1}", "proto": "dhcp", "priority": i + 1})
    if wan_fixed and wan_fixed.get("address"):
        # the box's own fixed address on the first internet port (recommended: routers and devices point at it)
        from django.core.exceptions import ValidationError
        w = WanLink.objects.get(iface=wan_fixed["iface"] if wan_fixed.get("iface") in wan_ifaces else wan_ifaces[0])
        w.proto, w.address, w.gateway = "static", wan_fixed["address"].strip(), (wan_fixed.get("gateway") or "").strip()
        w.serve_dhcp, w.serve_dns = bool(serve_dhcp), bool(serve_dns or serve_dhcp)
        try:
            w.full_clean()
        except ValidationError as e:
            raise ValueError("Fixed address: " + " ".join(m for ms in e.message_dict.values() for m in ms)) from None
        w.save()
        dns = [x.strip() for x in (wan_fixed.get("dns") or "").replace(" ", ",").split(",") if x.strip()]
        if dns:
            for x in dns:
                ipaddress.IPv4Address(x)
            from .models import NetworkSettings
            ns = NetworkSettings.get()
            ns.dns_upstream = ",".join(dns)
            ns.save()
    if hotspot_ifaces:
        Bridge.objects.update_or_create(name="br-hs", defaults={"ports": ",".join(hotspot_ifaces), "isolate_ports": True})
        Network.objects.update_or_create(name="Hotspot", defaults={"iface": "br-hs", "cidr": hotspot_cidr, "zone": "hotspot",
                                                                   "lease_time": "1h", "dhcp_start": "", "dhcp_end": ""})
    if lan_ifaces:
        Bridge.objects.update_or_create(name="br-lan", defaults={"ports": ",".join(lan_ifaces)})
        Network.objects.update_or_create(name="Office LAN", defaults={"iface": "br-lan", "cidr": lan_cidr, "zone": "lan",
                                                                      "dhcp_start": "", "dhcp_end": ""})
    for n in Network.objects.all():  # fill DHCP ranges
        n.full_clean()
        n.save()
    for d in ["wave.com", "*.wave.com", "modempay.com", "*.modempay.com", "captive.apple.com"]:
        WalledGarden.objects.get_or_create(entry=d)
    if starter_plans and not Plan.all_objects.exists():
        for i, (name, price, typ, minutes, days, down, up, devs, color) in enumerate([
            ("1 Hour", 10, "uptime", 60, 7, 3072, 1024, 1, "#0b7a4b"),
            ("Day Pass", 25, "validity", 1440, 1, 4096, 1536, 1, "#1d6fa5"),
            ("Week Pass", 120, "validity", 10080, 7, 5120, 2048, 2, "#7b4bb7"),
            ("Month Pass", 400, "validity", 43200, 30, 6144, 2048, 3, "#c0392b"),
            ("Night Owl 22:00–06:00", 15, "validity", 480, 1, 8192, 2048, 1, "#2c3e50"),
        ]):
            p = Plan.objects.create(name=name, price=price, plan_type=typ, minutes=minutes, validity_days=days,
                                    down_kbps=down, up_kbps=up, max_devices=devs, color=color, position=i)
            if name.startswith("Night"):
                import datetime
                p.hour_start, p.hour_end = datetime.time(22, 0), datetime.time(6, 0)
                p.save()
    if not PortalTheme.objects.exists():
        PortalTheme.objects.create(name="Default", active=True, title=f"Welcome to {business}")
    if not PaymentGateway.objects.exists():
        PaymentGateway.objects.create(kind="sandbox", name="Mobile money (test mode)", enabled=False)


def update_blocklists():
    """Download enabled DNS block lists into one dnsmasq include."""
    import requests
    from apps.core.services.config_builder import BLOCKLIST_FILE
    from agent import client as agent
    from engine.dnsmasq import render_blocklist
    from .models import Blocklist
    dom_re = re.compile(r"^(?:0\.0\.0\.0|127\.0\.0\.1)?\s*([a-z0-9][a-z0-9.\-]*\.[a-z]{2,})\s*$")
    all_domains = set()
    for bl in Blocklist.objects.filter(enabled=True):
        try:
            text = requests.get(bl.url, timeout=60).text
        except Exception:
            continue
        doms = {m.group(1) for line in text.lower().splitlines() if (m := dom_re.match(line.split("#")[0].strip()))}
        doms.discard("localhost")
        bl.domain_count, bl.last_updated = len(doms), timezone.now()
        bl.save(update_fields=["domain_count", "last_updated"])
        all_domains |= doms
    agent.call("write_file", path=BLOCKLIST_FILE, content=render_blocklist(all_domains))
    agent.call("service", name="dnsmasq", action="restart")
    return len(all_domains)
