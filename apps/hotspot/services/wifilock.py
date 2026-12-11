"""Wi-Fi router lock for members — a member's login works only through their own Wi-Fi router.

Members share their username and password; every friend who uses it is a voucher not sold. A member whose home or
shop router is plugged into the hotspot network reaches the box with *that router's* MAC and IP address (the router
does NAT). Locking the member to it makes the login useless anywhere else:

* the box portal and the RADIUS check (MikroTiks this box controls) refuse a login from another place;
* a session is tied to its IP and MAC in the kernel, so leaving the router means logging in again — and that is
  refused; saving a lock also ends the member's sessions that are open somewhere else right away.

A router line is a MAC, an IP (or a network 10.5.60.0/24, or a range 10.5.50.10-10.5.50.20), or both; every part of a
line must match. "Learn" locks the member to the place of their next login — the MAC/IP the box itself sees, never
what a phone claims. Same rules as TapTap's lock (core/member_wifi_lock.py in TapTap), which locks TapTap members.
"""
import ipaddress
import logging
import re

from django.core.exceptions import ValidationError
from django.utils import timezone

log = logging.getLogger("ehs.hotspot")

MODES = [("", "Off — the member can log in anywhere"), ("mac", "Router MAC address (recommended)"),
         ("mac_ip", "Router MAC and IP address"), ("ip", "Router IP, network or range")]
MAX_ROUTERS = 5


def norm_mac(mac):
    m = re.sub(r"[^0-9A-Fa-f]", "", str(mac or "")).upper()
    if len(m) != 12 or m == "0" * 12:
        return ""
    return ":".join(m[i:i + 2] for i in range(0, 12, 2))


def norm_ip_rule(text):
    """'10.5.50.7' · '10.5.60.0/24' · '10.5.50.10-10.5.50.20' → canonical; '' → ''. Raises ValueError."""
    t = str(text or "").strip()
    if not t:
        return ""
    if "-" in t:
        a, b = (ipaddress.IPv4Address(x.strip()) for x in t.split("-", 1))
        if int(b) < int(a):
            a, b = b, a
        return f"{a}-{b}" if a != b else str(a)
    if "/" in t:
        net = ipaddress.IPv4Network(t, strict=False)
        return str(net.network_address) if net.prefixlen == 32 else str(net)
    return str(ipaddress.IPv4Address(t))


def ip_in(rule, ip):
    if not rule or not ip:
        return False
    try:
        addr = ipaddress.IPv4Address(str(ip).strip())
        if "-" in rule:
            a, b = (ipaddress.IPv4Address(x) for x in rule.split("-", 1))
            return a <= addr <= b
        if "/" in rule:
            return addr in ipaddress.IPv4Network(rule, strict=False)
        return addr == ipaddress.IPv4Address(rule)
    except ValueError:
        return False


def parse(text, mode):
    """Router lines → [(mac, ip_rule, label)]. Raises ValidationError with a message for the form."""
    out = []
    for n, raw in enumerate(str(text or "").splitlines(), 1):
        line, _, label = raw.partition("#")
        parts = [p for p in re.split(r"[\s,;]+", line.strip()) if p]
        if not parts:
            continue
        mac = ip = ""
        for p in parts:
            if norm_mac(p) and not re.match(r"^\d+\.\d+", p):
                mac = norm_mac(p)
                continue
            try:
                ip = norm_ip_rule(p)
            except ValueError:
                raise ValidationError({"lock_routers": f"Line {n}: “{p}” is not a MAC address (1C:3B:F3:12:AB:7E) or an IP, "
                                                       "network (10.5.60.0/24) or range (10.5.50.10-10.5.50.20)."})
        if mode == "mac" and not mac:
            raise ValidationError({"lock_routers": f"Line {n}: give the router's MAC address, or choose to recognise it by IP."})
        if mode == "ip" and not ip:
            raise ValidationError({"lock_routers": f"Line {n}: give the router's IP address, network or range."})
        if mode == "mac_ip" and not (mac and ip):
            raise ValidationError({"lock_routers": f"Line {n}: give both the router's MAC and IP address."})
        out.append((mac if mode != "ip" else "", ip if mode != "mac" else "", label.strip()[:40]))
    if len(out) > MAX_ROUTERS:
        raise ValidationError({"lock_routers": f"At most {MAX_ROUTERS} routers per member."})
    return out


def render(routers):
    return "\n".join(" ".join(x for x in (mac, ip) if x) + (f"  # {label}" if label else "") for mac, ip, label in routers)


def clean_member(m):
    """Called by Member.clean(): normalise the router lines; a lock needs routers or learning."""
    if not m.lock_mode:
        if m.lock_routers.strip():
            m.lock_routers = render(parse(m.lock_routers, "mac_ip_any"))
        return
    routers = parse(m.lock_routers, m.lock_mode)
    if not routers and not m.lock_learn:
        raise ValidationError({"lock_routers": "Add the member's router, or tick “learn the router of the next login”."})
    m.lock_routers = render(routers)


def _matches(mac, ip, router):
    rmac, rip, _ = router
    if not rmac and not rip:
        return False
    if rmac and norm_mac(mac) != rmac:
        return False
    if rip and not ip_in(rip, ip):
        return False
    return True


def state(m, mac, ip):
    """'off' · 'ok' · 'learn' (this place becomes theirs) · 'refused'."""
    if not getattr(m, "lock_mode", ""):
        return "off"
    try:
        routers = parse(m.lock_routers, m.lock_mode)
    except ValidationError:
        return "off"                  # a broken lock must never shut a paying member out; the form shows the problem
    if any(_matches(mac, ip, r) for r in routers):
        return "ok"
    if m.lock_learn and not routers and (norm_mac(mac) or (m.lock_mode == "ip" and ip)):
        return "learn"
    return "ok" if not routers else "refused"


def describe(m):
    try:
        routers = parse(m.lock_routers, m.lock_mode)
    except ValidationError:
        routers = []
    names = [label or mac or ip for mac, ip, label in routers]
    if not names:
        return "their own Wi-Fi router"
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def message(m):
    return f"This membership works only through {describe(m)}. Connect there, or buy a voucher to browse here."


def check(m, mac, ip, where="portal"):
    """At login: learn the place, or record and return the refusal message (None = go on)."""
    st = state(m, mac, ip)
    if st == "learn":
        mac_n = norm_mac(mac)
        line = (mac_n if m.lock_mode != "ip" else "", ip if m.lock_mode in ("ip", "mac_ip") else "",
                f"learned {timezone.localtime():%d %b}")
        type(m).objects.filter(pk=m.pk).update(lock_routers=render([line]), lock_learn=False)
        m.lock_routers, m.lock_learn = render([line]), False
        log.info("member %s locked to %s %s (learned at %s login)", m.username, line[0], line[1], where)
        return None
    if st != "refused":
        return None
    from django.db.models import F
    type(m).objects.filter(pk=m.pk).update(
        lock_refused=F("lock_refused") + 1,
        lock_last_refused=f"{timezone.localtime():%d %b %H:%M} · {norm_mac(mac) or '?'} {ip or ''} ({where})"[:120])
    return message(m)


def sweep(m):
    """After the lock changed: end the member's sessions that are not at an allowed place. Returns how many."""
    from ..models import Session
    from .auth import close_session
    n = 0
    for s in Session.objects.filter(member=m, status="active"):
        if state(m, s.mac, s.ip) == "refused":
            close_session(s, "not on its Wi-Fi router")
            n += 1
    return n
