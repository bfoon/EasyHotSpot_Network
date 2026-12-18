"""The starter configuration for a new MikroTik: one RouterOS script, every port and address in a SETTINGS block at
the top (the rest never needs touching). Built from what was learned on TapTap K (hAP ax3, two Starlinks, December
2026): customers on a hotspot bridge with the router's own DHCP and login page, a management port, a port for the box,
both lines shared per logged-in customer with failover, the Wi-Fi on the hotspot, the session keeper.

Run it on a router reset with no default configuration — best at the reset itself, so a dropped Winbox session can't
stop it half way:

    /system reset-configuration no-defaults=yes skip-backup=yes run-after-reset=ehs-starter.rsc

The box makes it with your values (MikroTik routers › Starter configuration, or `ehs router-starter`); the manual and
the PDF carry the same script with TapTap K's values.
"""
import ipaddress
import re
from pathlib import Path

from django.utils import timezone

BODY = Path(__file__).resolve().parent.parent / "data" / "starter-body.rsc"
PORT = re.compile(r"^[A-Za-z0-9._/-]{1,32}$")
TEXT = re.compile(r'^[^"$\\\[\]{};\r\n]{1,32}$')
NAME = re.compile(r"^[A-Za-z0-9.-]{1,63}$")

# key, label, default, help — in the order of the SETTINGS block
FIELDS = [
    ("routerName", "Router name", "TapTap K", "Its identity: the name the box and TapTap show."),
    ("wan1Port", "Internet line 1 port", "ether1", "The cable from the first ISP router (Starlink)."),
    ("wan1Gw", "Line 1 gateway", "192.168.1.1", "That ISP router's address. Blank: no line sharing."),
    ("wan2Port", "Internet line 2 port", "ether3", "The second ISP router. Blank: one line only."),
    ("wan2Gw", "Line 2 gateway", "192.168.0.1", "That ISP router's address (must differ from line 1's)."),
    ("hsPorts", "Customer ports", "ether2", "Ports to access points or switches, comma-separated (the Wi-Fi joins by itself)."),
    ("hsAddr", "Customer network (router address)", "172.16.0.1/16", "The router on the customers' side."),
    ("hsPool", "Customer address range", "172.16.1.1-172.16.255.254", "What phones get from the router's DHCP."),
    ("adminPort", "Management port", "ether4", "Your laptop's port (Winbox). Blank: none."),
    ("adminAddr", "Management network (router address)", "192.168.88.1/24", ""),
    ("adminPool", "Management address range", "192.168.88.10-192.168.88.100", ""),
    ("boxPort", "EasyHotSpot box port", "ether5", "The cable to the box."),
    ("boxAddr", "Box network (router address)", "10.10.10.1/29", "The box takes another address here (10.10.10.2)."),
    ("loginName", "Login page name", "login.wifi", "What phones show for the login page."),
    ("wifi", "Router Wi-Fi on the hotspot", "yes", "yes or no."),
    ("ssid", "Wi-Fi name", "TapTap WiFi", "Open network: the login page is the lock."),
    ("country", "Wi-Fi country", "Gambia", "Sets the legal channels and power."),
    ("dns", "DNS servers", "1.1.1.1,8.8.8.8,9.9.9.9", "Not the ISPs': they fail with their line."),
    ("keeper", "Session keeper", "yes", "Dropped customers logged back in by themselves (yes or no)."),
]
DEFAULTS = {k: d for k, _, d, _ in FIELDS}


class StarterError(ValueError):
    pass


def _net(v, label):
    try:
        i = ipaddress.IPv4Interface(v)
    except ValueError:
        raise StarterError(f"{label}: “{v}” is not an address like 172.16.0.1/16.") from None
    if i.network.prefixlen > 30 or i.ip == i.network.network_address:
        raise StarterError(f"{label}: use the router's own address in the network, e.g. 172.16.0.1/16.")
    return i


def _range(v, net, label):
    a, _, b = v.partition("-")
    try:
        lo, hi = ipaddress.IPv4Address(a.strip()), ipaddress.IPv4Address(b.strip())
    except ValueError:
        raise StarterError(f"{label}: write it like 172.16.1.1-172.16.255.254.") from None
    if not (lo in net.network and hi in net.network and lo <= hi):
        raise StarterError(f"{label}: {v} must lie inside {net.network}.")
    if net.ip in (lo, hi) or (lo < net.ip < hi):
        raise StarterError(f"{label}: leave the router's own address {net.ip} out of the range.")
    return f"{lo}-{hi}"


def clean(values):
    """Values from the form, the CLI or defaults → checked values (raises StarterError with what is wrong)."""
    v = {k: str((values or {}).get(k, DEFAULTS[k]) if (values or {}).get(k) is not None else DEFAULTS[k]).strip()
         for k in DEFAULTS}
    for k in ("wan1Port", "boxPort"):
        if not PORT.match(v[k]):
            raise StarterError(f"{dict((f[0], f[1]) for f in FIELDS)[k]}: “{v[k]}” is not a port name like ether1.")
    for k in ("wan2Port", "adminPort"):
        if v[k] and not PORT.match(v[k]):
            raise StarterError(f"“{v[k]}” is not a port name like ether3.")
    hs = [p.strip() for p in v["hsPorts"].split(",") if p.strip()]
    if any(not PORT.match(p) for p in hs):
        raise StarterError("Customer ports: names like ether2, separated by commas.")
    used = [v["wan1Port"], v["wan2Port"], v["adminPort"], v["boxPort"], *hs]
    used = [p for p in used if p]
    dup = sorted({p for p in used if used.count(p) > 1})
    if dup:
        raise StarterError(f"{', '.join(dup)} is used twice: each port has one job.")
    v["hsPorts"] = ",".join(hs)
    if not hs and v["wifi"] != "yes":
        raise StarterError("No customer port and no Wi-Fi: customers would have no way in.")
    for k in ("wan1Gw", "wan2Gw"):
        if v[k]:
            try:
                v[k] = str(ipaddress.IPv4Address(v[k]))
            except ValueError:
                raise StarterError(f"“{v[k]}” is not a gateway address like 192.168.1.1.") from None
    if v["wan2Port"] and v["wan1Gw"] and v["wan1Gw"] == v["wan2Gw"]:
        raise StarterError("Both lines have the same gateway: give one ISP router another network (192.168.0.1).")
    hsn, adn, bxn = _net(v["hsAddr"], "Customer network"), _net(v["adminAddr"], "Management network"), \
        _net(v["boxAddr"], "Box network")
    nets = [("customer", hsn), ("management", adn), ("box", bxn)]
    for i, (a, x) in enumerate(nets):
        for b, y in nets[i + 1:]:
            if x.network.overlaps(y.network):
                raise StarterError(f"The {a} and {b} networks overlap ({x.network}, {y.network}).")
    for g in (v["wan1Gw"], v["wan2Gw"]):
        if g and any(ipaddress.IPv4Address(g) in n.network for _, n in nets):
            raise StarterError(f"The ISP router {g} is inside one of your own networks: change that network.")
    v["hsPool"] = _range(v["hsPool"], hsn, "Customer address range")
    v["adminPool"] = _range(v["adminPool"], adn, "Management address range")
    if not NAME.match(v["loginName"]) or "." not in v["loginName"]:
        raise StarterError("Login page name: a name like login.wifi.")
    for k in ("routerName", "ssid", "country"):
        if not TEXT.match(v[k]):
            raise StarterError(f"{k}: up to 32 characters, without quotes, $, brackets or semicolons.")
    dns = [d.strip() for d in v["dns"].split(",") if d.strip()]
    try:
        v["dns"] = ",".join(str(ipaddress.IPv4Address(d)) for d in dns) or DEFAULTS["dns"]
    except ValueError:
        raise StarterError("DNS servers: addresses like 1.1.1.1, comma-separated.") from None
    for k in ("wifi", "keeper"):
        v[k] = "yes" if v[k].lower() in ("yes", "y", "on", "true", "1") else "no"
    v["_nets"] = {"hs": hsn, "admin": adn, "box": bxn}
    return v


def header(v):
    hsn, adn, bxn = v["_nets"]["hs"], v["_nets"]["admin"], v["_nets"]["box"]
    sharing = "yes" if v["wan2Port"] and v["wan1Gw"] and v["wan2Gw"] else "no (one line, or a gateway left blank)"
    lines = [
        "# ===== EasyHotSpot starter configuration for a new MikroTik (RouterOS 7) =====",
        f"# Made {timezone.now():%d %b %Y}. Change the values in SETTINGS only.",
        "# How to run it (the router must have no configuration, or be reset with this script):",
        "#   1. Winbox > Files: upload this file as ehs-starter.rsc",
        "#   2. New Terminal: /system reset-configuration no-defaults=yes skip-backup=yes run-after-reset=ehs-starter.rsc",
        "#   (or, on a router already reset with no defaults: /import ehs-starter.rsc)",
        "# Then connect to the management port and set the users (see the guide).",
        f"# Line sharing: {sharing}.",
        "{",
        "# ---------- SETTINGS: change these ----------",
    ]
    for k, label, _, hint in FIELDS:
        lines.append(f"# {label}" + (f" - {hint}" if hint else ""))
        lines.append(f':local {k} "{v[k]}"')
    lines += [
        "# worked out from the networks above (change them together with them)",
        f':local hsGw "{hsn.ip}"',
        f':local hsNet "{hsn.network}"',
        f':local adminGw "{adn.ip}"',
        f':local adminNet "{adn.network}"',
        f':local boxNet "{bxn.network}"',
    ]
    return "\n".join(lines)


def render(values=None):
    """The whole script, ready to upload."""
    v = clean(values)
    return header(v) + "\n" + BODY.read_text()


def notes(values=None):
    """What the owner does after the script ran — for the page, the CLI and the guide."""
    v = clean(values)
    adn, bxn = v["_nets"]["admin"], v["_nets"]["box"]
    box_ip = str(next(h for h in bxn.network.hosts() if h != bxn.ip))
    return {
        "laptop": f"Plug the laptop into {v['adminPort'] or 'the management port'}: it gets an address from "
                  f"{adn.network}; Winbox to {adn.ip}.",
        "users": ["/user add name=YOUR-NAME group=full password=YOUR-PASSWORD",
                  "/user add name=easyhotspot group=full password=ANOTHER-PASSWORD",
                  "/user disable admin"],
        "box": f"On the box: give its port toward the router the address {box_ip}/{bxn.network.prefixlen}, gateway "
               f"{bxn.ip}. Then MikroTik routers > Add: address {bxn.ip}, user easyhotspot.",
        "box_ip": box_ip,
    }
