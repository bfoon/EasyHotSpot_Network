"""What the DHCP leases page tells about each address (templates/network/leases.html): the pools and how full they
are, an address map, the kind of device, who is logged in on it, how long its lease still runs, its traffic today."""
import ipaddress
import re

from django.utils import timezone

MAP_CELLS = 512            # the address map shows at most this many squares (bigger pools: a square per few addresses)
SOON = 30 * 60             # a lease that ends within 30 minutes is "ending soon"

# (kind, icon, label, words in the vendor or the host name) — the first that matches wins
KINDS = [
    ("camera", "bi-camera-video", "Camera", ("hikvision", "dahua", "uniview", "reolink", "ezviz", "imou", "axis comm",
                                              "hanwha", "ipcam", "ipc-", "nvr", "dvr", "camera", "-cam")),
    ("printer", "bi-printer", "Printer", ("printer", "epson", "canon", "brother", "xerox", "kyocera", "ricoh", "lexmark",
                                           "npi", "laserjet", "deskjet", "officejet")),
    ("tv", "bi-tv", "TV / streamer", ("smart-tv", "smarttv", "-tv", "tv-", "roku", "chromecast", "firetv", "fire-tv",
                                       "bravia", "tizen", "webos", "androidtv", "android-tv", "appletv", "apple-tv")),
    ("console", "bi-controller", "Game console", ("playstation", "ps4", "ps5", "xbox", "nintendo")),
    ("router", "bi-router", "Router / access point", ("mikrotik", "routerboard", "ubiquiti", "unifi", "tp-link", "tplink",
                                                        "tenda", "netgear", "zte", "huawei-hg", "ruckus", "cambium",
                                                        "router", "-ap", "ap-")),
    ("tablet", "bi-tablet", "Tablet", ("ipad", "tablet", "-tab", "tab-", "galaxy-tab", "lenovo-tab")),
    ("laptop", "bi-laptop", "Computer", ("laptop", "desktop", "macbook", "imac", "-pc", "pc-", "windows", "thinkpad",
                                          "probook", "elitebook", "latitude", "inspiron", "ideapad", "vostro", "pavilion",
                                          "hewlett", "surface",
                                          "dell", "lenovo", "asustek", "acer", "intel corp", "liteon", "azurewave",
                                          "hon hai", "chromebook", "ubuntu", "linux")),
    ("phone", "bi-phone", "Phone", ("iphone", "android", "galaxy", "samsung", "apple", "xiaomi", "redmi", "poco",
                                     "tecno", "infinix", "itel", "transsion", "oppo", "vivo", "realme", "oneplus",
                                     "huawei", "honor", "nokia", "motorola", "pixel", "phone", "hmd global", "sm-")),
    ("iot", "bi-cpu", "Smart device", ("espressif", "esp32", "esp-", "tuya", "shelly", "sonoff", "raspberry",
                                        "arduino", "zkteco", "sensor")),
]


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-") or "net"


def kind_of(vendor="", hostname="", private=False):
    """(kind, icon, label) — a guess from the maker (the MAC's vendor) and the device's own name."""
    hay = f"{hostname or ''} {vendor or ''}".lower()
    for kind, icon, label, words in KINDS:
        if any(w in hay for w in words):
            return kind, icon, label
    if private:                    # a private (random) MAC and nothing else: phones and laptops do that, phones mostly
        return "phone", "bi-phone", "Phone (private address)"
    return "device", "bi-question-diamond", "Device"


def _seconds(text):
    """"12h", "30m", "1d", "90" (seconds) → seconds; "infinite" → None."""
    m = re.fullmatch(r"\s*(\d+)\s*([smhdw]?)\s*", str(text or ""))
    if not m:
        return None
    return int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[m.group(2)]


def ros_seconds(text):
    """A RouterOS duration ("44m7s", "1d2h", "00:10:00", "1w2d03:04:05") → seconds; None for "never" or nothing."""
    t = str(text or "").strip().lower()
    if not t or t in ("never", "none", "0", "infinite"):
        return None
    total, found = 0, False
    m = re.search(r"(\d+):(\d{2}):(\d{2})$", t)
    if m:
        total += int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        t, found = t[:m.start()], True
    for n, unit in re.findall(r"(\d+)(ms|w|d|h|m|s)", t):
        if unit != "ms":
            total += int(n) * {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
        found = True
    return total if found else None


def is_soon(left, total):
    """Ending soon: a device renews at half its lease, so one this close to the end has gone (or is going) away."""
    if left is None:
        return False
    return left < (min(SOON, total * 0.25) if total else SOON)


def _ip(v):
    try:
        return ipaddress.IPv4Address(str(v))
    except ValueError:
        return None


def _pool_range(start, end, cidr):
    """(first, last) addresses handed out — the network's own range, else what it would suggest."""
    a, b = _ip(start), _ip(end)
    if a and b and b >= a:
        return a, b
    try:
        hosts = list(ipaddress.IPv4Interface(cidr).network.hosts())
    except ValueError:
        return None, None
    if len(hosts) < 4:
        return None, None
    return hosts[min(9, len(hosts) - 2)], hosts[-1]


def _short(seconds):
    if seconds is None:
        return ""
    if seconds < 60:
        return f"{max(0, int(seconds))} s"
    if seconds < 3600:
        return f"{int(seconds // 60)} min"
    if seconds < 86400:
        h, m = divmod(int(seconds // 60), 60)
        return f"{h} h {m:02d}" if m else f"{h} h"
    return f"{int(seconds // 86400)} d {int(seconds % 86400 // 3600)} h"


def enrich(leases, *, sessions=True, traffic=True):
    """Adds to each box lease: kind/icon/kind_label, net (name), private, left / left_text / left_pct, soon, who
    (label, href, since, signed), bytes (24 hours) and drill (the Explorer's address for it). Returns the networks."""
    from apps.network.models import Network, WanLink
    from engine.util import MAC_RE
    now = timezone.now()
    nets = []
    for n in Network.objects.all():
        try:
            nets.append((ipaddress.IPv4Interface(n.cidr).network, n.name, _seconds(n.lease_time), n))
        except ValueError:
            continue
    for w in WanLink.objects.filter(serve_dhcp=True):
        try:
            nets.append((ipaddress.IPv4Interface(w.address).network, f"Main network ({w.name})", _seconds(w.dhcp_lease), w))
        except ValueError:
            continue
    who = {}
    if sessions:
        from apps.hotspot.models import Session
        ips = [l["ip"] for l in leases]
        macs = [l["mac"].lower() for l in leases]
        for s in (Session.objects.filter(status="active", nas__isnull=True).filter(ip__in=ips)
                  .select_related("voucher", "member").order_by("started_at")):
            who[s.ip] = s
        for s in (Session.objects.filter(status="active", nas__isnull=True, mac__in=macs)
                  .select_related("voucher", "member").order_by("started_at")):
            who.setdefault(s.mac.lower(), s)
    used = {}
    if traffic:
        try:
            from apps.core.modules import is_enabled
            if is_enabled("analytics"):
                from apps.analytics import queries
                used = {i["key"]: i["bytes"] for i in queries.top("device", "24h", "box", 2000)}
        except Exception:                                   # noqa: BLE001 - the page never fails for its extras
            used = {}
    for l in leases:
        mac = l["mac"].lower()
        l["private"] = bool(MAC_RE.fullmatch(mac) and int(mac[:2], 16) & 2)
        st = l.get("static")
        l["name"] = l.get("hostname") or (getattr(st, "name", "") if st else "") or ""
        l["kind"], l["icon"], l["kind_label"] = kind_of(l.get("vendor", ""), l["name"], l["private"])
        a = _ip(l["ip"])
        net = next((x for x in nets if a and a in x[0]), None)
        l["net"] = net[1] if net else ""
        l["net_key"] = slug(l["net"]) if net else ""
        total = net[2] if net else None
        exp = l.get("expires")
        if exp:
            left = (exp - now).total_seconds()
            l["left"], l["left_text"] = left, _short(left)
            l["left_pct"] = max(0, min(100, round(100 * left / total))) if total else 100
            l["soon"] = is_soon(left, total)
        else:
            l["left"], l["left_text"], l["left_pct"], l["soon"] = None, "", 100, False
        s = who.get(l["ip"]) or who.get(mac)
        if s is not None:
            href = (f"/hotspot/vouchers/{s.voucher_id}/" if s.voucher_id else
                    f"/hotspot/members/{s.member_id}/" if s.member_id else "")
            l["who"] = {"label": s.label, "href": href, "since": s.started_at, "trial": bool(s.trial),
                        "bytes": (s.bytes_up or 0) + (s.bytes_down or 0)}
        else:
            l["who"] = None
        l["bytes"] = used.get(l["ip"], 0)
        l["drill"] = f"/analytics/explore/?view=drill&range=24h&source=box&path=device:{l['ip']}" if used else ""
    return nets


def pools(leases, static_rows):
    """One card per network the box hands addresses out on: how full, who is in, and a map of the addresses."""
    from apps.hotspot.models import MacRule
    from apps.network.models import Network, WanLink
    blocked = set(MacRule.objects.filter(action="block").values_list("mac", flat=True))
    reserved = {}
    for s in static_rows:
        reserved[s.ip] = s
    out = []
    items = [(n, n.name, n.cidr, n.dhcp_start, n.dhcp_end, n.get_zone_display(), n.zone)
             for n in Network.objects.filter(dhcp_enabled=True)]
    items += [(w, f"Main network ({w.name})", w.address, w.dhcp_start, w.dhcp_end, "Main network", "main")
              for w in WanLink.objects.filter(serve_dhcp=True)]
    for obj, name, cidr, start, end, zone_label, zone in items:
        first, last = _pool_range(start, end, cidr)
        if first is None:
            continue
        box = _ip(str(cidr).split("/")[0])
        size = int(last) - int(first) + 1
        by_ip = {}
        for l in leases:
            a = _ip(l["ip"])
            if a and first <= a <= last:
                by_ip[int(a)] = l
        mine = list(by_ip.values())
        res_here = [r for r in reserved.values() if _ip(r.ip) and first <= _ip(r.ip) <= last]
        state = {}
        for r in res_here:
            state[int(_ip(r.ip))] = ("reserved", r.name or r.mac)
        for i, l in by_ip.items():
            st = ("blocked" if l["mac"].lower() in blocked else "online" if l.get("who") else
                  "reserved" if l.get("static") else "soon" if l.get("soon") else "leased")
            state[i] = (st, l.get("hostname") or l["mac"])
        if box and first <= box <= last:
            state[int(box)] = ("box", "this box")
        step, cells = _cells(int(first), int(last), state)
        busy = len(by_ip) + sum(1 for r in res_here if int(_ip(r.ip)) not in by_ip)
        out.append({"name": name, "zone": zone, "zone_label": zone_label, "cidr": cidr, "first": str(first),
                    "last": str(last), "size": size, "leased": len(by_ip), "reserved": len(res_here),
                    "online": sum(1 for l in mine if l.get("who")), "soon": sum(1 for l in mine if l.get("soon")),
                    "private": sum(1 for l in mine if l.get("private")), "free": max(0, size - busy),
                    "pct": min(100, round(100 * busy / size)) if size else 0, "cells": cells, "step": step,
                    "key": slug(name)})
    return out


RANK = ["blocked", "online", "soon", "leased", "idle", "reserved", "box"]


def _cells(first, last, state):
    """The address map: a square per address (or per few, for a big pool), coloured by what it is."""
    size = last - first + 1
    step = max(1, -(-size // MAP_CELLS))
    cells = []
    for c0 in range(first, last + 1, step):
        span = range(c0, min(c0 + step, last + 1))
        got = [state[i] for i in span if i in state]
        if step == 1:
            st, what = got[0] if got else ("free", "free")
            cells.append({"ip": str(ipaddress.IPv4Address(c0)), "st": st, "t": f"{ipaddress.IPv4Address(c0)} · {what}"})
        else:
            st = min((g[0] for g in got), key=RANK.index) if got else "free"
            cells.append({"ip": str(ipaddress.IPv4Address(c0)), "st": st,
                          "t": f"{ipaddress.IPv4Address(c0)}–{ipaddress.IPv4Address(span[-1])} · {len(got)} in use"})
    return step, cells


# ---------------------------------------------------------------------------------------------- a MikroTik's leases
def enrich_router(r, *, traffic=True):
    """The same story for a MikroTik's own leases (its customers get addresses from the router, TapTap K): who is
    logged in (the box is their RADIUS: its sessions name the voucher), the traffic the router's flows showed, the
    pool each address is from and how long its lease still runs (the pool's lease time)."""
    from apps.hotspot.models import Session
    from engine.util import MAC_RE
    mt = r["mt"]
    pools = []
    for p in r.get("pools") or []:
        if p.get("ranges"):
            pools.append((min(a for a, _ in p["ranges"]), max(b for _, b in p["ranges"]), p))
    who = {}
    for x in (Session.objects.filter(status="active", nas=mt).select_related("voucher", "member").order_by("started_at")):
        who[x.ip] = x
        if x.mac:
            who.setdefault(x.mac.lower(), x)
    used = {}
    if traffic:
        try:
            from apps.core.modules import is_enabled
            if is_enabled("analytics"):
                from apps.analytics import queries
                used = {i["key"]: i["bytes"] for i in queries.top("device", "24h", f"mt:{mt.pk}", 2000)}
        except Exception:                                   # noqa: BLE001
            used = {}
    for l in r["rows"]:
        mac = (l.get("mac") or "").lower()
        l["private"] = bool(MAC_RE.fullmatch(mac) and int(mac[:2], 16) & 2)
        l["name"] = l.get("hostname") or ""
        l["kind"], l["icon"], l["kind_label"] = kind_of(l.get("vendor", ""), l["name"], l["private"])
        l["connected"] = l.get("status") == "bound"
        a = _ip(l["ip"])
        p = next((x for x in pools if a and x[0] <= int(a) <= x[1]), None)
        pool = p[2]["pool"] if p else ""
        l["net"] = f"{mt.name}" + (f" · {pool}" if pool else "")
        l["net_key"] = slug(f"mt-{mt.pk}-{pool or 'all'}")
        total = p[2].get("lease") if p else None
        left = ros_seconds(l.get("expires")) if not l.get("static") else None
        l["left"], l["left_text"] = left, _short(left) if left is not None else ""
        l["left_pct"] = max(0, min(100, round(100 * left / total))) if (left is not None and total) else 100
        l["soon"] = l["connected"] and is_soon(left, total)
        s = who.get(l["ip"]) or (who.get(mac) if mac else None)
        if s is not None:
            href = (f"/hotspot/vouchers/{s.voucher_id}/" if s.voucher_id else
                    f"/hotspot/members/{s.member_id}/" if s.member_id else "")
            l["who"] = {"label": s.label, "href": href, "since": s.started_at, "trial": bool(s.trial),
                        "bytes": (s.bytes_up or 0) + (s.bytes_down or 0)}
        else:
            l["who"] = None
        l["bytes"] = used.get(l["ip"], 0)
        l["drill"] = (f"/analytics/explore/?view=drill&range=24h&source=mt:{mt.pk}&path=device:{l['ip']}"
                      if used else "")
    return r


def router_pools(r):
    """The pool cards of a MikroTik (from its DHCP servers; without them, a /24 per network its leases are in)."""
    mt, rows = r["mt"], r["rows"]
    spans = []
    for p in r.get("pools") or []:
        if p.get("ranges"):
            spans.append((min(a for a, _ in p["ranges"]), max(b for _, b in p["ranges"]), p.get("pool") or p.get("server"),
                          p.get("lease")))
    if not spans:
        nets = {}
        for l in rows:
            a = _ip(l["ip"])
            if a:
                nets.setdefault(int(a) >> 8, 0)
        spans = [((n << 8) + 1, (n << 8) + 254, "", None) for n in sorted(nets)[:4]]
    out = []
    for first, last, pool, lease in spans:
        state, mine = {}, []
        for l in rows:
            a = _ip(l["ip"])
            if not a or not first <= int(a) <= last:
                continue
            mine.append(l)
            st = ("blocked" if l.get("blocked") else "online" if l.get("who") else "soon" if l.get("soon") else
                  "reserved" if l.get("static") and not l.get("connected") else "leased" if l.get("connected") else "idle")
            state[int(a)] = (st, l.get("hostname") or l.get("mac") or "")
        step, cells = _cells(first, last, state)
        size = last - first + 1
        name = mt.name + (f" · {pool}" if pool else "")
        out.append({"name": name, "zone": "router", "zone_label": "MikroTik", "cidr": "", "first": str(ipaddress.IPv4Address(first)),
                    "last": str(ipaddress.IPv4Address(last)), "size": size, "leased": sum(1 for l in mine if l.get("connected")),
                    "reserved": sum(1 for l in mine if l.get("static")), "online": sum(1 for l in mine if l.get("who")),
                    "soon": sum(1 for l in mine if l.get("soon")), "idle": sum(1 for l in mine if not l.get("connected")),
                    "private": sum(1 for l in mine if l.get("private")), "free": max(0, size - len(mine)),
                    "pct": min(100, round(100 * len(mine) / size)) if size else 0, "cells": cells, "step": step,
                    "lease": _short(lease) if lease else "", "key": slug(f"mt-{mt.pk}-{pool or 'all'}")})
    return out


def kpis(leases):
    return {"devices": len(leases), "online": sum(1 for l in leases if l.get("who")),
            "connected": sum(1 for l in leases if l.get("connected", True)),
            "reserved": sum(1 for l in leases if l.get("static")), "soon": sum(1 for l in leases if l.get("soon")),
            "private": sum(1 for l in leases if l.get("private")), "blocked": sum(1 for l in leases if l.get("blocked")),
            "kinds": _kinds(leases)}


def _kinds(leases):
    seen = {}
    for l in leases:
        k = (l.get("kind"), l.get("icon"), l.get("kind_label", "").split(" (")[0])
        seen[k] = seen.get(k, 0) + 1
    return [{"kind": k[0], "icon": k[1], "label": k[2], "n": n} for k, n in sorted(seen.items(), key=lambda kv: -kv[1])]


SORTS = {"ip": "Address", "name": "Name", "left": "Lease ends", "traffic": "Traffic today", "kind": "Kind"}


def sort(leases, key):
    if key == "name":
        leases.sort(key=lambda l: ((l.get("hostname") or "~").lower(), int(_ip(l["ip"]) or 0)))
    elif key == "left":
        leases.sort(key=lambda l: (l.get("left") is None, l.get("left") or 0))
    elif key == "traffic":
        leases.sort(key=lambda l: -(l.get("bytes") or 0))
    elif key == "kind":
        leases.sort(key=lambda l: (l.get("kind") or "", int(_ip(l["ip"]) or 0)))
    else:
        leases.sort(key=lambda l: int(_ip(l["ip"]) or 0))
    return leases
