"""
Active response: block attackers in the firewall, quarantine infected hotspot clients,
and make sure nothing — not the auto-responder, not an admin typo, not the AI — can
block the box's own management path.
"""
import datetime
import ipaddress
import logging

from django.core.cache import cache
from django.utils import timezone

from agent import client as agent

from ..models import BlockedHost, SecurityEvent, SecuritySettings, UserNotice

log = logging.getLogger("ehs.security")
MAX_MINUTES = 24 * 60
ADMIN_IPS_KEY = "security:admin-ips"


class BlockRefused(Exception):
    pass


def _net(x):
    try:
        return ipaddress.ip_network(str(x).strip(), strict=False)
    except ValueError:
        return None


def note_admin_ip(ip):
    """Admins who signed in recently are never blocked (their IP is kept for 24 h)."""
    if not ip:
        return
    ips = cache.get(ADMIN_IPS_KEY) or {}
    ips[ip] = timezone.now().timestamp()
    cutoff = timezone.now().timestamp() - 86400
    cache.set(ADMIN_IPS_KEY, {k: v for k, v in ips.items() if v > cutoff}, 86400)


def protected_reason(ip):
    """Why this address must never be blocked, or None."""
    try:
        addr = ipaddress.ip_address(str(ip))
    except ValueError:
        return "not a valid IP address"
    if addr.is_loopback or addr.is_unspecified or addr.is_multicast or str(addr) == "255.255.255.255":
        return "loopback / broadcast / multicast"
    ss = SecuritySettings.get()
    for w in ss.whitelist_list():
        n = _net(w)
        if n and addr in n:
            return f"in the Shield whitelist ({w})"
    if str(addr) in (cache.get(ADMIN_IPS_KEY) or {}):
        return "an administrator signed in from this address"
    from apps.firewall.models import FirewallSettings
    from apps.network.models import Network, NetworkSettings, WanLink
    fs = FirewallSettings.get()
    for src in [x.strip() for x in (getattr(fs, "mgmt_allow_from", "") or "").replace(",", "\n").splitlines() if x.strip()]:
        n = _net(src)
        if n and addr in n:
            return f"management is allowed from {src}"
    for n in Network.objects.all():
        try:
            itf = ipaddress.ip_interface(n.cidr)
        except ValueError:
            continue
        if addr == itf.ip:
            return f"it is the gateway of {n.name}"
        if n.zone == "mgmt" and addr in itf.network:
            return f"it is on the management network {n.name}"
    for w in WanLink.objects.all():
        for v in (w.gateway, (w.address or "").split("/")[0]):
            if v and str(addr) == v:
                return f"it is the gateway/address of WAN {w.name}"
    ns = NetworkSettings.get()
    ups = getattr(ns, "dns_upstream", "") or getattr(ns, "upstream_dns", "") or ""
    if str(addr) in ups.replace(",", " ").split():
        return "it is an upstream DNS server"
    try:
        from apps.taptap.models import TapTapLink
        tt = TapTapLink.get()
        if tt.server_ip and str(addr) == tt.server_ip:
            return "it is the TapTap server"
    except Exception:
        pass
    if str(addr) in taptap_ips():
        return "it is the TapTap server (updates, Link, platform check-ins)"
    return None


def taptap_ips():
    """The addresses of the TapTap server(s) the box talks to — looked up by name, kept an hour. Blocking one cuts the
    box off from TapTap: Link, platform check-ins and updates all time out (TapTap K, 18 Dec 2026: the Shield put
    185.167.96.175 in the box's own block set)."""
    ips = cache.get("security:taptap-ips")
    if ips is not None:
        return ips
    import socket
    from urllib.parse import urlparse
    hosts = {"taptapnetwork.com"}
    try:
        from apps.taptap.fleet import base_url
        hosts.add(urlparse(base_url()).hostname or "")
    except Exception:                                       # noqa: BLE001
        pass
    try:
        from apps.taptap.models import TapTapLink
        tt = TapTapLink.get()
        hosts |= {urlparse(tt.base_url or "").hostname or "", tt.server_host or "", tt.server_ip or ""}
    except Exception:                                       # noqa: BLE001
        pass
    ips = set()
    old = socket.getdefaulttimeout()
    socket.setdefaulttimeout(3)
    try:
        for h in sorted(x for x in hosts if x):
            try:
                ips |= {i[4][0] for i in socket.getaddrinfo(h, 443)}
            except OSError:
                pass
    finally:
        socket.setdefaulttimeout(old)
    ips = sorted(ips)
    cache.set("security:taptap-ips", ips, 3600 if ips else 300)
    return ips


def _router_customer(ip):
    try:
        from apps.mikrotik.services.protect import customer_of
        return customer_of(ip)
    except Exception:                                       # noqa: BLE001 — no MikroTik module
        return None


def hotspot_network(ip):
    from apps.network.models import Network
    try:
        addr = ipaddress.ip_address(str(ip))
    except ValueError:
        return None
    for n in Network.objects.filter(zone="hotspot"):
        try:
            if addr in ipaddress.ip_interface(n.cidr).network:
                return n
        except ValueError:
            continue
    return None


def block(ip, reason, by="auto", minutes=None, incident=None, kind=None, notify_user=True):
    """Block (internet address) or quarantine (hotspot client).  Returns the BlockedHost."""
    why = protected_reason(ip)
    if why:
        raise BlockRefused(f"{ip} is protected: {why}")
    if by in ("auto", "ai") and not hotspot_network(ip):
        mt = _router_customer(ip)
        if mt is not None:
            raise BlockRefused(f"{ip} is a customer of the router {mt.name} (its own DHCP gave the address) — "
                               "the box never blocks a router's customers by itself; block it by hand if you mean to")
    ss = SecuritySettings.get()
    base = int(minutes or ss.block_minutes or 60)
    if kind is None:
        kind = "quarantine" if hotspot_network(ip) and ss.quarantine_clients else "ip"
    week = timezone.now() - datetime.timedelta(days=7)
    strikes = BlockedHost.objects.filter(ip=ip, created__gte=week).count() + 1
    if minutes is None and by == "auto":
        base = base * (2 ** (strikes - 1))
    mins = max(1, min(int(base), MAX_MINUTES))
    existing = BlockedHost.objects.filter(ip=ip, active=True).first()
    until = timezone.now() + datetime.timedelta(minutes=mins)
    mac, who = "", ""
    if kind == "quarantine":
        from apps.hotspot.models import Session
        s = Session.objects.filter(ip=ip, status="active").select_related("voucher", "member").first()
        if s:
            mac, who = s.mac or "", s.label
            from apps.hotspot.services.auth import close_session
            close_session(s, "quarantined by EasyHotSpot Shield")
    if existing:
        existing.until, existing.reason, existing.strikes = until, reason[:255], strikes
        existing.save(update_fields=["until", "reason", "strikes", "updated"])
        bh = existing
    else:
        bh = BlockedHost.objects.create(kind=kind, ip=ip, mac=mac, reason=reason[:255], by=by, until=until,
                                        strikes=strikes, incident=incident)
    try:
        agent.call("ids_block", ip=ip, seconds=mins * 60, quarantine=(kind == "quarantine"))
    except agent.AgentError as e:
        log.warning("could not push block for %s: %s", ip, e)
    if kind == "quarantine" and notify_user:
        UserNotice.objects.filter(audience="ip", target=ip, created_by="shield").delete()
        UserNotice.objects.create(
            audience="ip", target=ip, level="danger", created_by="shield", until=until,
            title="Your device has been paused",
            message=("Our network security system saw this device behaving like it is infected (for example "
                     "attacking other devices or mining crypto-currency). Internet access is paused until "
                     f"{timezone.localtime(until):%H:%M}. Please run a virus scan or update your device. "
                     "Your voucher time is not used while paused."))
    from .ingest import record
    record({"source": "response", "severity": 4, "category": "Active response", "action": "blocked",
            "signature": f"{'Quarantined' if kind == 'quarantine' else 'Blocked'} {ip} for {mins} min — {reason}"[:255],
            "src_ip": ip, "who": who, "mac": mac}, score=False, correlate=False)
    if incident is not None:
        incident.log_action(f"{'Quarantined' if kind == 'quarantine' else 'Blocked'} {ip} for {mins} min", by=by)
        if incident.status == "open":
            incident.status = "contained"
        incident.save(update_fields=["actions_taken", "status", "updated"])
    return bh


def unblock(bh_or_ip, by="manual"):
    qs = BlockedHost.objects.filter(active=True)
    items = [bh_or_ip] if isinstance(bh_or_ip, BlockedHost) else list(qs.filter(ip=str(bh_or_ip)))
    for bh in items:
        bh.active = False
        bh.save(update_fields=["active", "updated"])
        UserNotice.objects.filter(audience="ip", target=bh.ip, created_by="shield").delete()
        try:
            agent.call("ids_unblock", ip=bh.ip)
        except agent.AgentError:
            pass
        SecurityEvent.objects.create(source="response", severity=5, category="Active response", action="allowed",
                                     signature=f"Unblocked {bh.ip} ({by})", src_ip=bh.ip)
    return len(items)


def expire():
    n = 0
    for bh in BlockedHost.objects.filter(active=True, until__lt=timezone.now()):
        bh.active = False
        bh.save(update_fields=["active", "updated"])
        n += 1
    # a block on an address that is protected now (TapTap's server, a gateway, the whitelist…) is lifted at once
    for bh in BlockedHost.objects.filter(active=True):
        why = protected_reason(bh.ip)
        if why and "administrator signed in" not in why:
            log.warning("lifting the block on %s: %s", bh.ip, why)
            n += unblock(bh, by="protected")
    return n


def sync_kernel():
    """Re-assert every active block (after reboot / agent restart)."""
    now = timezone.now()
    items = [{"ip": b.ip, "seconds": int((b.until - now).total_seconds()) if b.until else 0,
              "quarantine": b.kind == "quarantine"}
             for b in BlockedHost.objects.filter(active=True) if not b.until or b.until > now]
    try:
        agent.call("ids_sync", items=items)
    except agent.AgentError as e:
        log.warning("ids sync failed: %s", e)
    return len(items)


def quarantine_message(ip, mac=""):
    """For the captive portal: the notice that stops a quarantined device from logging in."""
    bh = BlockedHost.objects.filter(active=True, kind="quarantine", ip=ip).first()
    if not bh and mac:
        bh = BlockedHost.objects.filter(active=True, kind="quarantine", mac__iexact=mac).first()
    if not bh or (bh.until and bh.until < timezone.now()):
        return None
    left = bh.seconds_left
    return (f"This device is paused by the network's security system for another {max(1, (left or 0) // 60)} "
            "minutes because it looked infected. Please scan or update it, then try again.")
