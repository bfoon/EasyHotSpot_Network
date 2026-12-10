"""The box's own address on the network it shares with your main router — and the box as that network's DHCP
server and DNS forwarder.

Why a fixed address: MikroTik routers send their logins (RADIUS) to the box, printers and phones open its pages,
port forwards point at it.  An address from DHCP can change at the next lease; a fixed one never does.

  status(w)            what the box has on that port now: address, gateway, DNS, the DHCP server, lease time left
  suggestions(w)       fixed addresses to choose from: keep the current one, or free ones (nothing answers ARP)
  make_fixed(w, ...)   switch the port to a fixed address (saved; applied with begin_change)
  make_dhcp(w)         back to an address from DHCP (turns the DHCP server / DNS forwarder off)
  begin_change(...)    apply in safe mode and follow the box to its new address: the page you keep it from is
                       on the NEW address (a one-time link), so a wrong address simply rolls back by itself
  keep(token)          confirm; then routers that send RADIUS to the box are pointed at the new address
  other_dhcp(w)        which DHCP servers answer on that network (your router's, a rogue one…)
  serve_dhcp(w, ...)   the box becomes the main DHCP server: pool, gateway (your router), DNS handed out,
                       reservations for the MikroTik routers and devices already there (their addresses stay)
"""
import contextlib
import ipaddress
import logging
import secrets
import threading
import time

from django.core.cache import cache
from django.utils import timezone

log = logging.getLogger("ehs.network")
KEEP_TTL = 900
CHANGE_SECONDS = 180          # time to reach the box at its new address and press Keep


def _agent(cmd, **kw):
    from agent import client as agent
    return agent.call(cmd, **kw)


# ------------------------------------------------------------------ what it has now
def lease(iface):
    """{address "a/p", router, dns [..], server, lifetime, dynamic} from the agent (falls back to psutil)."""
    out = {"address": "", "router": "", "dns": [], "server": "", "lifetime": 0, "dynamic": False}
    try:
        info = _agent("lease_info", iface=iface, timeout=10) or {}
    except Exception:
        info = {}
    addrs = info.get("addresses") or []
    if info.get("address") and info.get("netmask"):
        with contextlib.suppress(ValueError):
            out["address"] = str(ipaddress.IPv4Interface(f"{info['address']}/{info['netmask']}"))
    if not out["address"] and addrs:
        out["address"] = addrs[0]
    if not out["address"]:
        with contextlib.suppress(Exception):
            import psutil
            for a in psutil.net_if_addrs().get(iface, []):
                if a.family == 2 and a.netmask:
                    out["address"] = str(ipaddress.IPv4Interface(f"{a.address}/{a.netmask}"))
                    break
    out["router"] = (info.get("router") or "").split()[0] if info.get("router") else ""
    if not out["router"]:                     # the kernel's routing table says it too (readable by anyone)
        with contextlib.suppress(OSError, ValueError, IndexError):
            import socket
            import struct
            for line in open("/proc/net/route").read().splitlines()[1:]:
                f = line.split()
                if f[0] == iface and f[1] == "00000000" and f[2] != "00000000":
                    out["router"] = socket.inet_ntoa(struct.pack("<L", int(f[2], 16)))
                    break
    out["dns"] = (info.get("dns") or "").split()
    out["server"] = info.get("server_address", "")
    with contextlib.suppress(ValueError, TypeError):
        out["lifetime"] = int(info.get("lifetime") or 0)
    out["dynamic"] = bool(info.get("dynamic") or info.get("server_address"))
    return out


def status(w):
    """What the page/console shows for one line."""
    lz = lease(w.iface) if w.proto != "pppoe" else {}
    cur = lz.get("address") or (w.address if w.proto == "static" else "")
    ip = cur.split("/")[0] if cur else ""
    private = False
    with contextlib.suppress(ValueError):
        a = ipaddress.IPv4Address(ip)
        private = a.is_private and not a.is_loopback and not a.is_link_local
    users = []
    with contextlib.suppress(Exception):
        from apps.mikrotik.models import MikroTik
        users = [m.name for m in MikroTik.objects.filter(enabled=True, box_address=ip)] if ip else []
    return {"wan": w, "address": cur, "ip": ip, "gateway": w.gateway if w.proto == "static" else lz.get("router", ""),
            "dns": lz.get("dns") or [], "server": lz.get("server", ""), "lifetime": lz.get("lifetime", 0),
            "fixed": w.proto == "static", "private": private, "routers": users,
            "recommend": w.proto in ("dhcp", "lte") and private,
            "can_serve": w.proto == "static" and private}


def recommendation():
    """For the dashboard: the first line whose private address comes from DHCP."""
    from .models import WanLink
    for w in WanLink.objects.filter(enabled=True, proto="dhcp"):
        try:
            st = status(w)
        except Exception:
            continue
        if st["recommend"]:
            return st
    return None


def suggestions(w, cur=None, count=3):
    """Fixed addresses to offer: the one it has now, then free ones high in the network (routers hand out
    addresses lower down; .250 and around are the usual home for fixed devices)."""
    st = cur or status(w)
    out = []
    if not st["address"]:
        return out
    itf = ipaddress.IPv4Interface(st["address"])
    out.append({"address": str(itf), "why": "the address it has now", "free": True, "current": True})
    hosts = list(itf.network.hosts())
    if len(hosts) < 8:
        return out
    taken = {st["ip"], st.get("gateway")}
    with contextlib.suppress(Exception):
        taken |= {r.get("ip") for r in _agent("neighbors", timeout=5) or []}
    cands = [str(h) for h in reversed(hosts[-12:]) if str(h) not in taken][:10]
    used = {}
    with contextlib.suppress(Exception):
        used = (_agent("addr_in_use", iface=w.iface, ips=cands, timeout=15) or {}).get("used") or {}
    for c in cands:
        if c not in used:
            out.append({"address": f"{c}/{itf.network.prefixlen}", "why": "free — nothing answered", "free": True})
        if len(out) > count:
            break
    return out


def in_use(w, ip):
    """'' when nothing answers for the address on this port, else the MAC that does."""
    try:
        return (_agent("addr_in_use", iface=w.iface, ip=ip, timeout=10) or {}).get("mac", "")
    except Exception:
        return ""


# ------------------------------------------------------------------ changing it
def make_fixed(w, address, gateway, dns=None, by="admin"):
    """Save a fixed address for this line (nothing changes on the wire until it is applied).  → plan"""
    from django.core.exceptions import ValidationError

    from .models import NetworkSettings
    old = status(w)
    address = address.strip()
    if "/" not in address and old["address"]:
        address = f"{address}/{ipaddress.IPv4Interface(old['address']).network.prefixlen}"
    w.proto, w.address, w.gateway = "static", address, (gateway or old["gateway"] or "").strip()
    try:
        w.full_clean()
    except ValidationError as e:
        raise ValueError(" ".join(m for ms in e.message_dict.values() for m in ms)) from None
    new_ip = str(ipaddress.IPv4Interface(address).ip)
    if new_ip != old["ip"]:
        mac = in_use(w, new_ip)
        if mac:
            raise ValueError(f"{new_ip} is already used by another device ({mac}). Choose a free address.")
    w.save()
    if dns:
        servers = [x.strip() for x in dns.replace(" ", ",").split(",") if x.strip()]
        for x in servers:
            ipaddress.IPv4Address(x)
        ns = NetworkSettings.get()
        if servers and ",".join(servers) != ns.dns_upstream:
            ns.dns_upstream = ",".join(servers)
            ns.save()
    return {"wan": str(w.pk), "name": w.name, "iface": w.iface, "old": old["ip"], "new": new_ip,
            "address": address, "gateway": w.gateway, "by": by}


def make_dhcp(w, by="admin"):
    old = status(w)
    w.proto, w.address, w.gateway = "dhcp", "", ""
    w.serve_dhcp = w.serve_dns = False
    w.save()
    return {"wan": str(w.pk), "name": w.name, "iface": w.iface, "old": old["ip"], "new": "", "address": "",
            "gateway": "", "by": by}


def begin_change(plan, browser_host="", seconds=CHANGE_SECONDS, apply=True):
    """Apply in safe mode (it rolls back by itself unless kept) — in the background, so the answer reaches the
    browser before the address moves.  → {"keep_url", "new_url", "same_page", "seconds", "token"}"""
    token = secrets.token_urlsafe(18)
    plan = {**plan, "deadline": time.time() + seconds, "seconds": seconds}
    cache.set(f"addr:keep:{token}", plan, KEEP_TTL)
    host = (browser_host or "").split(":")[0]
    same = not host or host != plan.get("old") or not plan.get("new") or plan.get("new") == host
    target = host if same and host else plan.get("new") or host
    port = (browser_host or "").partition(":")[2]
    base = f"http://{target}{':' + port if port and port not in ('80',) else ''}"
    if apply:
        threading.Thread(target=_apply_later, args=(seconds,), daemon=True).start()
    return {"token": token, "keep_url": f"{base}/keep/{token}/", "new_url": f"{base}/", "same_page": same,
            "seconds": seconds}


def _done_in_thread():
    """A background thread's own database connection is closed when it ends (never the main thread's)."""
    if threading.current_thread() is not threading.main_thread():
        from django.db import connection
        connection.close()


def _apply_later(seconds):
    from apps.core.services.apply import apply_config
    time.sleep(1.2)                                   # the browser has its answer first
    try:
        rec = apply_config(safe=True, seconds=seconds)
        if rec.status == "failed":
            log.warning("address change not applied: %s", rec.error)
    finally:
        _done_in_thread()


def pending(token):
    return cache.get(f"addr:keep:{token}")


def keep(token, by="admin"):
    """The admin reached the box at its new address and keeps it."""
    from apps.core.services.apply import confirm
    plan = pending(token)
    if not plan:
        raise ValueError("This link has expired — if the change wasn't kept, the box went back to its old address.")
    res = confirm()
    cache.delete(f"addr:keep:{token}")
    with contextlib.suppress(Exception):
        from apps.core.models import audit
        audit(None, "network.address", None, old=plan.get("old"), new=plan.get("new"), by=by)
    threading.Thread(target=after_change, args=(plan,), daemon=True).start()
    return {**plan, **(res or {})}


def after_change(plan):
    """Everything that pointed at the old address follows: MikroTik routers' RADIUS (and their firewall
    exceptions), the firewall's lists."""
    out = {}
    try:
        from apps.core.modules import is_enabled
        if is_enabled("mikrotik"):
            from apps.mikrotik.models import MikroTik
            from apps.mikrotik.services import routeros
            for mt in MikroTik.objects.filter(enabled=True, mode="hotspot"):
                if not mt.connected:
                    continue
                try:
                    if routeros.box_address(mt) != mt.box_address:
                        routeros.connect(mt)
                        out[mt.name] = "pointed at the new address"
                except Exception as e:
                    out[mt.name] = str(e)[:160]
            with contextlib.suppress(Exception):
                from apps.mikrotik.services.locate import sync_firewall
                sync_firewall(force=True)
    finally:
        _done_in_thread()
    log.warning("box address %s → %s: %s", plan.get("old"), plan.get("new"), out)
    return out


# ------------------------------------------------------------------ the box as DHCP server / DNS forwarder
def other_dhcp(w, wait=4.5):
    """DHCP servers answering on this line's network, the box's own marked."""
    try:
        res = _agent("dhcp_servers", iface=w.iface, wait=wait, timeout=int(wait) + 10) or {}
    except Exception as e:
        return {"error": str(e)[:200], "servers": []}
    own = {w.ip, status(w)["ip"]} - {""}
    servers = []
    for s in res.get("servers") or []:
        servers.append({**s, "box": s.get("server") in own or s.get("from") in own})
    cache.set(f"net:dhcp:seen:{w.iface}", {"at": timezone.now().isoformat(), "servers": servers}, 86400)
    return {"servers": servers, "dry": res.get("dry", False)}


def known_devices(w):
    """Devices whose address should stay as it is when the box takes over DHCP: MikroTik routers and devices
    from the Devices list on this network, with their MAC addresses (from the box's neighbour table)."""
    net = w.network
    neigh = {}
    with contextlib.suppress(Exception):
        neigh = {r["ip"]: (r.get("mac") or "").lower() for r in _agent("neighbors", timeout=5) or [] if r.get("ip")}
    out = []
    with contextlib.suppress(Exception):
        from apps.mikrotik.models import MikroTik
        for m in MikroTik.objects.filter(enabled=True):
            with contextlib.suppress(ValueError):
                if ipaddress.IPv4Address(m.host) in net:
                    macs = set(((m.setup or {}).get("fp") or {}).get("macs") or [])
                    mac = neigh.get(m.host) or (sorted(macs)[0] if len(macs) == 1 else "")
                    out.append({"name": m.identity or m.name, "ip": m.host, "mac": mac, "kind": "MikroTik"})
    with contextlib.suppress(Exception):
        from apps.devices.models import Device
        for d in Device.objects.exclude(ip__isnull=True):
            with contextlib.suppress(ValueError):
                if ipaddress.IPv4Address(d.ip) in net and d.ip not in {o["ip"] for o in out}:
                    out.append({"name": d.name, "ip": d.ip, "mac": (d.mac or neigh.get(d.ip) or "").lower(),
                                "kind": d.get_kind_display()})
    return out


def serve_dhcp(w, start="", end="", lease="12h", router="", dns="box", dns_custom="", reserve=True, by="admin"):
    """Make the box the main DHCP server on this line's network.  → (saved line, reservations made)"""
    from django.core.exceptions import ValidationError

    from .models import StaticLease
    if w.proto != "static":
        raise ValueError("Give the box a fixed address on this network first — a DHCP server can't get its own "
                         "address from DHCP.")
    w.serve_dhcp = True
    w.dhcp_start, w.dhcp_end, w.dhcp_lease = start.strip(), end.strip(), (lease or "12h").strip()
    w.dhcp_router, w.dhcp_dns, w.dhcp_dns_custom = router.strip(), dns or "box", dns_custom.strip()
    try:
        w.full_clean()
    except ValidationError as e:
        raise ValueError(" ".join(m for ms in e.message_dict.values() for m in ms)) from None
    w.save()
    made = []
    if reserve:
        for d in known_devices(w):
            if d["mac"] and d["ip"] != w.ip:
                StaticLease.objects.update_or_create(wan=w, mac=d["mac"], defaults={
                    "ip": d["ip"], "name": "".join(c if c.isalnum() or c in "-." else "-" for c in d["name"])[:63]})
                made.append(d)
    return w, made


def stop_dhcp(w):
    w.serve_dhcp = False
    w.save(update_fields=["serve_dhcp", "updated"])


def serve_dns(w, on=True):
    if on and w.proto != "static":
        raise ValueError("Give the box a fixed address on this network first — devices need an address for their "
                         "DNS server that never changes.")
    if not on and w.serve_dhcp and w.dhcp_dns == "box":
        raise ValueError("The box's DHCP hands itself out as DNS — choose another DNS for the DHCP first.")
    w.serve_dns = on
    if on:
        w.full_clean()
    w.save(update_fields=["serve_dns", "updated"])


def leases_on(w):
    """Addresses the box handed out on this line's network."""
    from .services import read_leases
    if w.proto != "static":
        return []
    net = w.network
    out = []
    with contextlib.suppress(Exception):
        for r in read_leases():
            with contextlib.suppress(ValueError):
                if ipaddress.IPv4Address(r["ip"]) in net:
                    out.append(r)
    return out


def point_routers_dns(w):
    """MikroTik routers on this network ask the box for names (it caches and filters)."""
    from apps.mikrotik.models import MikroTik
    from apps.mikrotik.services.routeros import api
    if not w.serve_dns:
        raise ValueError("Turn on the DNS forwarder first.")
    out = {}
    for m in MikroTik.objects.filter(enabled=True):
        with contextlib.suppress(ValueError):
            if ipaddress.IPv4Address(m.host) not in w.network:
                continue
        try:
            with api(m, timeout=10) as c:
                dns = c.get_resource("/ip/dns")
                dns.set(servers=w.ip)
            out[m.name] = "ok"
        except Exception as e:
            out[m.name] = str(e)[:160]
    return out


def watch_rogues():
    """Every 15 minutes: on each network where the box hands out addresses, does another DHCP server answer?
    (a home router plugged into the hotspot, or the main router's DHCP left on)."""
    from apps.monitoring.services import notify

    from .models import Network, WanLink
    seen = {}
    ports = [(n.iface, n.gateway_ip, n.name) for n in Network.objects.filter(dhcp_enabled=True)]
    ports += [(w.iface, w.ip, f"the network behind {w.name}") for w in WanLink.objects.filter(enabled=True,
                                                                                              serve_dhcp=True)]
    for iface, own, label in ports:
        try:
            res = _agent("dhcp_servers", iface=iface, wait=4.5, timeout=20) or {}
        except Exception:
            continue
        others = [s for s in res.get("servers") or [] if s.get("server") != own and s.get("from") != own]
        cache.set(f"net:dhcp:seen:{iface}", {"at": timezone.now().isoformat(),
                                             "servers": [{**s, "box": s not in others} for s in res.get("servers") or []]},
                  86400)
        if others:
            seen[label] = others
            o = others[0]
            notify("warning", "network", f"Another DHCP server on {label}",
                   f"{o.get('server')} ({o.get('mac')}) also hands out addresses there (it offered {o.get('offered')}"
                   f", gateway {o.get('router') or '?'}). Devices may get a wrong address — turn its DHCP off or "
                   "unplug it.", dedupe_minutes=360)
    return seen
