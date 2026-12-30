"""The address to type for this box, as it is *now*: for the console, its QR code and `ehs`.

It is read from the kernel each time (never from the settings: a lease can bring another address), and each address says
which network it is on and whether the admin page opens from there. First comes the one a person nearby can use:

1. addresses on a cable or Wi-Fi that is really connected, on a network the firewall lets in to the admin page;
2. the network an admin signed in from last, before one nobody ever used;
3. the office network, then the network above the box (the port with the way to the internet), then the hotspot's.

Never shown: Docker's, virtual machines' and tunnels' own networks. No phone can open those, and they were what the
console showed first on some boxes."""
import ipaddress
import json
import logging
import re
import subprocess
import time

log = logging.getLogger("ehs.network")
INSIDE = re.compile(r"^(lo|docker\d*|br-[0-9a-f]{12}|veth|virbr|vnet|vm[nt]|wg|ehs-?|tun|tap|ifb|dummy|lxc|lxd|podman|cni|flannel|cali|zt|tailscale|sit|gre|ip6)")
KIND = {"office": 0, "above": 1, "other": 2, "hotspot": 3}


def _ip(*args):
    try:
        r = subprocess.run(["ip", "-j", "-4", *args], capture_output=True, text=True, timeout=4)
        return json.loads(r.stdout or "[]") if r.returncode == 0 else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def _connected(name, link):
    """A cable without anything at the other end keeps its address: nobody can open that one."""
    if "NO-CARRIER" in (link.get("flags") or []) or link.get("operstate") in ("DOWN", "LOWERLAYERDOWN", "DORMANT"):
        return False
    return "UP" in (link.get("flags") or ["UP"])


def kernel():
    """[{iface, ip, prefix, second, up}] and {iface: address it speaks with} for the ways to the internet, best first."""
    out = []
    for link in _ip("addr", "show"):
        name = link.get("ifname") or ""
        for a in link.get("addr_info") or []:
            if a.get("family", "inet") != "inet" or not a.get("local"):
                continue
            out.append({"iface": name, "ip": a["local"], "prefix": int(a.get("prefixlen") or 32), "up": _connected(name, link),
                        "second": bool(a.get("secondary") or a.get("deprecated") or a.get("preferred_life_time") == 0)})
    if not out:                                          # no `ip` here
        import psutil
        stats = psutil.net_if_stats()
        for name, addrs in psutil.net_if_addrs().items():
            for a in addrs:
                if a.family == 2:
                    out.append({"iface": name, "ip": a.address, "up": bool(stats.get(name) and stats[name].isup), "second": False,
                                "prefix": ipaddress.ip_network(f"0.0.0.0/{a.netmask or '255.255.255.255'}").prefixlen})
    ways = {}
    for r in sorted(_ip("route", "show", "default"), key=lambda r: r.get("metric") or 0):
        for hop in r.get("nexthops") or [r]:             # several lines at once: one route with several ways
            ways.setdefault(hop.get("dev") or "", r.get("prefsrc") or "")
    return out, ways


def _known():
    """What the box's settings say about its ports, and who may open the admin page."""
    from apps.core.models import AdminSeen
    from apps.firewall.models import FirewallSettings

    from .models import Network, WanLink
    fs = FirewallSettings.get()
    allow = []
    for x in (fs.mgmt_allow_from or "").splitlines():
        try:
            allow.append(ipaddress.ip_network(x.strip(), strict=False))
        except ValueError:
            continue
    seen = []
    for x in AdminSeen.recent():
        try:
            seen.append(ipaddress.ip_address(x))
        except ValueError:
            continue
    return {"nets": {n.iface: n for n in Network.objects.all()}, "wans": {w.iface: w for w in WanLink.objects.filter(enabled=True)},
            "wan_access": fs.wan_access, "allow": allow, "seen": seen}


def places(read=None, known=None):
    """[{ip, url, iface, name, kind, opens, seen, main}], the one to type first."""
    addrs, ways = (read or kernel)()
    try:
        k = known or _known()
    except Exception:                                    # noqa: BLE001 - the database is away: the kernel's answer is enough
        k = {"nets": {}, "wans": {}, "wan_access": True, "allow": [], "seen": []}
    office = any(n.zone in ("lan", "mgmt") for n in k["nets"].values())
    rows = []
    for at, a in enumerate(addrs):
        name, ip = a["iface"], ipaddress.ip_address(a["ip"])
        net, wan = k["nets"].get(name), k["wans"].get(name)
        if not a["up"] or ip.is_loopback or ip.is_link_local or (INSIDE.match(name) and not (net or wan)):
            continue
        around = ipaddress.ip_interface(f"{a['ip']}/{a['prefix']}").network
        seen = next((i for i, x in enumerate(k["seen"]) if x in around and x != ip), None)
        kind = ("hotspot" if net.zone in ("hotspot", "guest") else "office") if net else "above" if wan or name in ways else "other"
        if kind == "office":
            opens = True
        elif kind == "hotspot":
            opens = net.zone == "hotspot"
        else:                                            # the same rules as the firewall's (engine/nft.py: lifeline)
            opens = bool(k["wan_access"] or seen is not None or any(around.overlaps(x) for x in k["allow"]) or (not office and ip.is_private))
        want = (net.cidr if net else wan.address if wan and wan.proto == "static" else "").split("/")[0]
        rows.append({"ip": a["ip"], "url": f"http://{a['ip']}/", "iface": name, "kind": kind, "opens": opens, "seen": seen is not None,
                     "name": net.name if net else wan.name if wan else name,
                     "_": (not opens, kind == "hotspot", 999 if seen is None else seen, KIND[kind], list(ways).index(name) if name in ways else 99,
                           a["ip"] != (ways.get(name) or want or a["ip"]), a["second"], at)})
    rows.sort(key=lambda r: r["_"])
    for i, r in enumerate(rows):
        r.pop("_")
        r["main"] = i == 0
    return rows


_kept = {"at": -99.0, "rows": []}


def now(age=4):
    """places(), read again at most every few seconds. Never raises: a screen must not go dark for this."""
    if time.monotonic() - _kept["at"] > age:
        try:
            _kept["rows"] = places()
        except Exception:                                # noqa: BLE001
            log.exception("the box's own address")
        _kept["at"] = time.monotonic()
    return _kept["rows"]


def where(r):
    """'on the network Office', for one of places()."""
    return {"office": f"for phones and computers on {r['name']}", "hotspot": f"for phones on the hotspot {r['name']}",
            "above": f"on your router's network ({r['name']})"}.get(r["kind"], f"on the network at port {r['name']}")
