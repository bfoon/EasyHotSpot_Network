"""
Firewall rule packs — ready-made protections an owner can switch on or off with one click.

Each pack installs ordinary FirewallRule rows (tagged with ``preset``) so they show in the rules list, can be
edited or disabled like any rule, and are removed cleanly by switching the pack off. Packs marked ``default``
are installed on new boxes (setup wizard / first boot) and offered on upgraded ones.
"""
from django.db import transaction

CATEGORIES = [
    ("essential", "Essential protection", "bi-shield-check"),
    ("hotspot", "Hotspot business", "bi-wifi"),
    ("abuse", "Stop abuse & malware", "bi-bug"),
    ("control", "Control & policies", "bi-sliders"),
]

BOGONS = """0.0.0.0/8
127.0.0.0/8
169.254.0.0/16
192.0.0.0/24
192.0.2.0/24
198.18.0.0/15
198.51.100.0/24
203.0.113.0/24
224.0.0.0/4
240.0.0.0/4"""

PRIVATE = """10.0.0.0/8
172.16.0.0/12
192.168.0.0/16
100.64.0.0/10
169.254.0.0/16"""

LISTS = {
    "ehs_bogons": ("Addresses that never come from the internet (spoofed)", BOGONS),
    "ehs_private": ("Private networks (modems, office LANs, CGNAT)", PRIVATE),
}


def R(comment, **kw):
    kw.setdefault("chain", "forward")
    kw.setdefault("action", "drop")
    kw.setdefault("proto", "any")
    return {"comment": comment, **kw}


CLIENTS = ("hotspot", "guest")      # rules for client zones are created once per zone

PACKS = [
    # ------------------------------------------------------------ essential
    {"key": "antispoof", "cat": "essential", "default": True, "icon": "bi-incognito",
     "name": "Drop spoofed internet traffic",
     "what": "Drops packets from the internet that claim to come from impossible addresses (bogons).",
     "why": "Spoofed sources are used in floods and reflection attacks; real traffic never uses them.",
     "lists": ["ehs_bogons"],
     "rules": [R("Shield pack: spoofed source to the box", chain="input", src_zone="wan", src_list="ehs_bogons"),
               R("Shield pack: spoofed source through the box", src_zone="wan", src_list="ehs_bogons")]},
    {"key": "flood_guard", "cat": "essential", "default": True, "icon": "bi-water",
     "name": "Flood guard for the box",
     "what": "Limits pings to 20 per second and new TCP packets from the internet to 400 per second; the excess is dropped.",
     "why": "Keeps the web UI, the portal and TapTap reachable during a ping or SYN flood.",
     "rules": [R("Shield pack: ping flood", chain="input", src_zone="wan", proto="icmp", rate_limit=20),
               R("Shield pack: TCP flood", chain="input", src_zone="wan", proto="tcp", rate_limit=400)]},
    {"key": "modem_guard", "cat": "essential", "default": True, "icon": "bi-router",
     "name": "Protect your ISP modem and private networks",
     "what": "Hotspot and guest users cannot reach private addresses beyond the box — your ISP modem's admin page "
             "(192.168.x.1), office LANs, cameras or another customer's CGNAT neighbours.",
     "why": "Stops customers from changing your modem settings or poking at private equipment.",
     "lists": ["ehs_private"],
     "rules": [R("Shield pack: clients to private networks", src_zone=z, dst_list="ehs_private") for z in CLIENTS]},
    # ------------------------------------------------------------ abuse
    {"key": "worm_block", "cat": "abuse", "default": True, "icon": "bi-bug",
     "name": "Block Windows file-sharing worms",
     "what": "Drops SMB, NetBIOS and MS-RPC (135, 137–139, 445) from clients to the internet.",
     "why": "WannaCry-style worms spread over these ports; no normal internet use needs them.",
     "rules": [r for z in CLIENTS for r in (
         R("Shield pack: SMB / RPC worms (TCP)", src_zone=z, dst_zone="wan", proto="tcp", dport="135,139,445"),
         R("Shield pack: NetBIOS (UDP)", src_zone=z, dst_zone="wan", proto="udp", dport="137-138"))]},
    {"key": "iot_botnet", "cat": "abuse", "default": True, "icon": "bi-robot",
     "name": "Stop IoT botnets (Telnet)",
     "what": "Drops Telnet (23, 2323) from clients to the internet.",
     "why": "Infected cameras and phones scan the internet for Telnet logins; this keeps your public IP off blacklists.",
     "rules": [R("Shield pack: Telnet botnet scans", src_zone=z, dst_zone="wan", proto="tcp", dport="23,2323")
               for z in CLIENTS]},
    {"key": "spam_block", "cat": "abuse", "default": True, "icon": "bi-envelope-x",
     "name": "Stop spam bots",
     "what": "Rejects direct mail sending (port 25) from clients. Normal e-mail apps use 465 / 587 and keep working.",
     "why": "One infected laptop sending spam gets your shared public IP blacklisted for everyone.",
     "rules": [R("Shield pack: direct SMTP (spam bots)", src_zone=z, dst_zone="wan", proto="tcp", dport="25",
                 action="reject") for z in CLIENTS]},
    {"key": "miner_block", "cat": "abuse", "default": False, "icon": "bi-currency-bitcoin",
     "name": "Block crypto-mining pools",
     "what": "Drops the usual mining-pool ports (3333, 4444, 5555, 7777, 14444, 45700).",
     "why": "Mining malware eats your bandwidth and the client's battery. (Shield's IDS also detects it by content.)",
     "rules": [R("Shield pack: mining pools", src_zone=z, dst_zone="wan", proto="tcp",
                 dport="3333,4444,5555,7777,14444,45700") for z in CLIENTS]},
    {"key": "remote_scan", "cat": "abuse", "default": False, "icon": "bi-pc-display",
     "name": "Block outgoing remote-desktop scans",
     "what": "Drops RDP (3389) and VNC (5900–5901) from hotspot users to the internet.",
     "why": "Hotspot users rarely need remote desktop; infected devices use it to brute-force servers.",
     "rules": [R("Shield pack: RDP / VNC out", src_zone="hotspot", dst_zone="wan", proto="tcp", dport="3389,5900-5901")]},
    # ------------------------------------------------------------ hotspot business
    {"key": "no_torrent", "cat": "hotspot", "default": False, "icon": "bi-cloud-download",
     "name": "Save bandwidth: block BitTorrent ports",
     "what": "Drops the default BitTorrent ports (6881–6999, 51413) from hotspot users.",
     "why": "One torrent can fill a shared line. Pair with Shield's IDS BitTorrent detection for clients that change ports.",
     "rules": [R("Shield pack: BitTorrent (TCP)", src_zone="hotspot", dst_zone="wan", proto="tcp", dport="6881-6999,51413"),
               R("Shield pack: BitTorrent (UDP)", src_zone="hotspot", dst_zone="wan", proto="udp", dport="6881-6999,51413")]},
    {"key": "no_dot", "cat": "hotspot", "default": True, "icon": "bi-shield-lock",
     "name": "Keep DNS filtering effective (block DNS-over-TLS)",
     "what": "Drops DNS-over-TLS (853) from clients, so phones fall back to the box's DNS.",
     "why": "Private-DNS on Android bypasses your walled garden, block lists and per-site statistics.",
     "rules": [r for z in CLIENTS for r in (
         R("Shield pack: DNS-over-TLS (TCP)", src_zone=z, dst_zone="wan", proto="tcp", dport="853"),
         R("Shield pack: DNS-over-QUIC (UDP)", src_zone=z, dst_zone="wan", proto="udp", dport="853"))]},
    {"key": "no_quic", "cat": "hotspot", "default": False, "icon": "bi-speedometer",
     "name": "Fairer speeds: block QUIC (UDP 443)",
     "what": "Drops QUIC so apps use TCP/HTTPS. YouTube, Google and Facebook fall back automatically.",
     "why": "QUIC is hard to shape fairly and hides site names; many hotspot operators block it.",
     "rules": [R("Shield pack: QUIC", src_zone="hotspot", dst_zone="wan", proto="udp", dport="443,80")]},
    {"key": "no_vpn", "cat": "control", "default": False, "icon": "bi-incognito",
     "name": "Block common VPNs",
     "what": "Drops OpenVPN, WireGuard, IPsec and PPTP default ports from hotspot users.",
     "why": "VPNs bypass the walled garden and content filtering. Some customers need them — enable with care.",
     "rules": [R("Shield pack: VPN (UDP)", src_zone="hotspot", dst_zone="wan", proto="udp", dport="500,1194,1701,4500,51820"),
               R("Shield pack: VPN (TCP)", src_zone="hotspot", dst_zone="wan", proto="tcp", dport="1194,1723")]},
    {"key": "quiet_hours", "cat": "control", "default": False, "icon": "bi-moon-stars",
     "name": "Quiet hours for the guest network (00:00–05:00)",
     "what": "Guest Wi-Fi has no internet between midnight and 5 am. Edit the rule to change the hours or days.",
     "why": "For schools, churches and youth centres that close at night.",
     "rules": [R("Shield pack: guest quiet hours", src_zone="guest", dst_zone="wan", time_start="00:00", time_end="05:00")]},
    {"key": "admin_lan_only", "cat": "control", "default": False, "icon": "bi-person-lock",
     "name": "Box management from the LAN only",
     "what": "Drops SSH (22) and the RouterOS API (8728) from hotspot and guest users to the box.",
     "why": "Belt and braces: they are already closed by default; this makes it explicit and visible.",
     "rules": [R("Shield pack: SSH / API from clients", chain="input", src_zone=z, proto="tcp", dport="22,8728")
               for z in CLIENTS]},
]
BY_KEY = {p["key"]: p for p in PACKS}
BASE_POSITION = 20        # packs run before custom rules (default position 100)


def installed():
    from .models import FirewallRule
    return set(FirewallRule.objects.exclude(preset="").values_list("preset", flat=True))


def _models(apps=None):
    if apps is None:
        from .models import AddressList, FirewallRule
        return AddressList, FirewallRule
    return apps.get_model("firewall", "AddressList"), apps.get_model("firewall", "FirewallRule")


def install(key, apps=None):
    AddressList, FirewallRule = _models(apps)
    pack = BY_KEY[key]
    if FirewallRule.objects.filter(preset=key).exists():
        return 0
    with transaction.atomic():
        lists = {}
        for name in pack.get("lists", []):
            desc, entries = LISTS[name]
            al, _ = AddressList.objects.get_or_create(name=name, defaults={"description": desc, "entries": entries,
                                                                           "preset": "shield"})
            lists[name] = al
        pos = BASE_POSITION + [p["key"] for p in PACKS].index(key) * 2
        n = 0
        for r in pack["rules"]:
            data = dict(r)
            if data.get("src_list"):
                data["src_list"] = lists[data["src_list"]]
            if data.get("dst_list"):
                data["dst_list"] = lists[data["dst_list"]]
            FirewallRule.objects.create(position=pos, preset=key, enabled=True, **data)
            n += 1
    return n


def remove(key):
    from .models import AddressList, FirewallRule
    n = FirewallRule.objects.filter(preset=key).delete()[0]
    still = set()
    for p in PACKS:
        if p["key"] != key and FirewallRule.objects.filter(preset=p["key"]).exists():
            still.update(p.get("lists", []))
    for name in BY_KEY[key].get("lists", []):
        if name not in still:
            AddressList.objects.filter(name=name, preset="shield").delete()
    return n


def install_defaults(apps=None):
    return sum(install(p["key"], apps) for p in PACKS if p["default"])


def grouped():
    have = installed()
    out = []
    for key, label, icon in CATEGORIES:
        packs = [{**p, "on": p["key"] in have, "count": len(p["rules"])} for p in PACKS if p["cat"] == key]
        out.append({"key": key, "label": label, "icon": icon, "packs": packs})
    return out


def missing_defaults():
    have = installed()
    return [p for p in PACKS if p["default"] and p["key"] not in have]
