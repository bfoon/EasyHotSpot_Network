"""Network monitor for a MikroTik: interfaces with live speeds, the routing table, who is on the LAN
(ARP, DHCP leases, neighbours), connection count — plus ping / traceroute from the router itself and
static routes the box adds and takes back (tagged, so it never touches routes it did not make)."""
import ipaddress
import re

from .routeros import TAG, RouterError, _rows, api

ROUTE_TAG = f"{TAG}: route"


def _b(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def interfaces(conn):
    rows = _rows(conn, "/interface")
    names = [r["name"] for r in rows if r.get("running") == "true" and r.get("disabled") != "true"]
    live = {}
    if names:
        try:
            for m in conn.get_resource("/interface").call("monitor-traffic", {"interface": ",".join(names), "once": ""}):
                live[m.get("name")] = (_b(m.get("rx-bits-per-second")), _b(m.get("tx-bits-per-second")))
        except Exception:
            pass
    out = []
    for r in rows:
        rx, tx = live.get(r.get("name"), (0, 0))
        out.append({"name": r.get("name"), "type": r.get("type", ""), "running": r.get("running") == "true",
                    "disabled": r.get("disabled") == "true", "comment": r.get("comment", ""),
                    "mac": (r.get("mac-address") or "").lower(), "rx_bytes": _b(r.get("rx-byte")),
                    "tx_bytes": _b(r.get("tx-byte")), "rx_bps": rx, "tx_bps": tx,
                    "rx_drop": _b(r.get("rx-drop")), "tx_drop": _b(r.get("tx-drop")),
                    "errors": _b(r.get("rx-error")) + _b(r.get("tx-error")), "link_downs": _b(r.get("link-downs"))})
    return out


def routes(conn):
    out = []
    for r in _rows(conn, "/ip/route"):
        flags = []
        if r.get("active") == "true":
            flags.append("active")
        if r.get("dynamic") == "true":
            flags.append("dynamic")
        if r.get("connect") == "true":
            flags.append("connected")
        if r.get("disabled") == "true":
            flags.append("disabled")
        if r.get("static") == "true" or (r.get("dynamic") != "true" and r.get("connect") != "true"):
            flags.append("static")
        out.append({"id": r.get("id"), "dst": r.get("dst-address", ""), "gateway": r.get("gateway", ""),
                    "via": r.get("immediate-gw") or r.get("gateway-status", ""), "distance": r.get("distance", ""),
                    "table": r.get("routing-table") or r.get("routing-mark") or "main", "comment": r.get("comment", ""),
                    "flags": flags, "ours": (r.get("comment") or "").startswith(ROUTE_TAG)})
    def key(x):
        try:
            n = ipaddress.ip_network(x["dst"], strict=False)
            return (0, n.prefixlen, int(n.network_address))
        except ValueError:
            return (1, 0, 0)
    return sorted(out, key=key)


def lan(conn):
    leases = {}
    try:
        for l in _rows(conn, "/ip/dhcp-server/lease"):
            leases[l.get("address")] = {"host": l.get("host-name", ""), "status": l.get("status", ""),
                                        "static": l.get("dynamic") != "true", "last_seen": l.get("last-seen", ""),
                                        "server": l.get("server", "")}
    except Exception:
        pass
    arp = []
    for a in _rows(conn, "/ip/arp"):
        ip = a.get("address")
        arp.append({"ip": ip, "mac": (a.get("mac-address") or "").lower(), "iface": a.get("interface", ""),
                    "complete": a.get("complete", "true") == "true" and bool(a.get("mac-address")),
                    **leases.pop(ip, {"host": "", "status": "", "static": False, "last_seen": "", "server": ""})})
    for ip, l in leases.items():                                   # leased but not seen in ARP right now
        arp.append({"ip": ip, "mac": "", "iface": "", "complete": False, **l})
    neigh = []
    try:
        for n in _rows(conn, "/ip/neighbor"):
            neigh.append({"identity": n.get("identity", ""), "ip": n.get("address", ""), "mac": n.get("mac-address", ""),
                          "iface": n.get("interface", ""), "platform": n.get("platform", ""),
                          "board": n.get("board", ""), "version": n.get("version", "")})
    except Exception:
        pass
    return sorted(arp, key=lambda x: _ipkey(x["ip"])), neigh


def _ipkey(ip):
    try:
        return int(ipaddress.ip_address(ip))
    except (TypeError, ValueError):
        return 0


def connections(conn):
    try:
        r = conn.get_resource("/ip/firewall/connection").call("print", {"count-only": ""})
        if r and "ret" in r[0]:
            return _b(r[0]["ret"])
    except Exception:
        pass
    try:
        return len(_rows(conn, "/ip/firewall/connection"))
    except Exception:
        return None


def snapshot(mt):
    """Everything for the Network page in one API login."""
    with api(mt, timeout=15) as c:
        arp, neigh = lan(c)
        return {"interfaces": interfaces(c), "routes": routes(c), "arp": arp, "neighbors": neigh,
                "connections": connections(c),
                "addresses": [{"address": a.get("address"), "iface": a.get("interface"), "dynamic": a.get("dynamic") == "true"}
                              for a in _rows(c, "/ip/address")]}


def live(mt):
    with api(mt, timeout=8) as c:
        return {"interfaces": [{k: i[k] for k in ("name", "rx_bps", "tx_bps", "running", "rx_bytes", "tx_bytes")}
                               for i in interfaces(c)], "connections": connections(c)}


# ------------------------------------------------------------------ tools that run on the router
_HOST = re.compile(r"^[A-Za-z0-9.\-:]{1,253}$")


def _target(x):
    x = (x or "").strip()
    if not _HOST.match(x):
        raise RouterError("Enter an IP address or a host name.")
    return x


def ping(mt, address, count=4):
    address = _target(address)
    with api(mt, timeout=max(8, count * 2 + 4)) as c:
        rows = c.get_resource("/").call("ping", {"address": address, "count": str(max(1, min(int(count), 10)))})
    replies = [r for r in rows if r.get("time")]
    last = rows[-1] if rows else {}
    times = []
    for r in replies:
        m = re.match(r"(?:(\d+)ms)?(?:(\d+)us)?", r.get("time", ""))
        if m:
            times.append(int(m.group(1) or 0) + int(m.group(2) or 0) / 1000)
    return {"address": address, "host": last.get("host", address), "sent": _b(last.get("sent")) or len(rows),
            "received": _b(last.get("received")) or len(replies), "loss": last.get("packet-loss", ""),
            "min": min(times) if times else None, "avg": round(sum(times) / len(times), 1) if times else None,
            "max": max(times) if times else None,
            "lines": [f"{r.get('host', '')}  {r.get('time') or r.get('status') or 'timeout'}" for r in rows if "seq" in r]}


def traceroute(mt, address):
    address = _target(address)
    with api(mt, timeout=40) as c:
        rows = c.get_resource("/tool").call("traceroute", {"address": address, "count": "3", "max-hops": "20"})
    last = {}
    for r in rows:
        sec = r.get(".section", "0")
        last.setdefault(sec, []).append(r)
    hops = last[max(last, key=lambda s: int(s) if str(s).isdigit() else 0)] if last else []
    return {"address": address, "hops": [{"n": i + 1, "address": h.get("address", "") or "*", "loss": h.get("loss", ""),
                                          "avg": h.get("avg", ""), "best": h.get("best", ""), "worst": h.get("worst", ""),
                                          "status": h.get("status", "")} for i, h in enumerate(hops)]}


def add_route(mt, dst, gateway, distance=1, note=""):
    try:
        dst = str(ipaddress.ip_network(dst.strip(), strict=False))
    except ValueError:
        raise RouterError("Destination must be a network like 10.20.0.0/16.")
    gateway = (gateway or "").strip()
    try:
        ipaddress.ip_address(gateway)
    except ValueError:
        if not re.match(r"^[\w.\-]{1,64}$", gateway):
            raise RouterError("Gateway must be an IP address or an interface name.")
    with api(mt, timeout=10) as c:
        c.get_resource("/ip/route").add(**{"dst-address": dst, "gateway": gateway,
                                           "distance": str(max(1, min(int(distance or 1), 255))),
                                           "comment": f"{ROUTE_TAG} {note}".strip()[:120]})
    return dst


def remove_route(mt, rid):
    with api(mt, timeout=10) as c:
        res = c.get_resource("/ip/route")
        for r in res.get():
            if r.get("id") == rid:
                if not (r.get("comment") or "").startswith(ROUTE_TAG):
                    raise RouterError("The box only removes routes it added — change this one in Winbox.")
                res.remove(id=rid)
                return True
    return False


def dhcp_pools(c):
    """The router's DHCP servers, each with its pool's address ranges and its lease time (for the leases page's address
    map and time-left rings): [{"server", "pool", "interface", "ranges": [[first, last]] (ints), "lease": seconds}]."""
    from apps.network.lease_story import ros_seconds
    try:
        servers = _rows(c, "/ip/dhcp-server")
        named = {p.get("name"): p.get("ranges", "") for p in _rows(c, "/ip/pool")}
    except Exception:                                           # noqa: BLE001 — an old router: no map, nothing else lost
        return []
    out = []
    for sv in servers:
        ranges = []
        for part in (named.get(sv.get("address-pool", "")) or "").split(","):
            part = part.strip()
            try:
                if "/" in part:
                    n = ipaddress.ip_network(part, strict=False)
                    a, b = int(n.network_address) + 1, int(n.broadcast_address) - 1
                elif "-" in part:
                    x, y = part.split("-", 1)
                    a, b = int(ipaddress.IPv4Address(x.strip())), int(ipaddress.IPv4Address(y.strip()))
                elif part:
                    a = b = int(ipaddress.IPv4Address(part))
                else:
                    continue
            except ValueError:
                continue
            if b >= a:
                ranges.append([a, b])
        out.append({"server": sv.get("name", ""), "pool": sv.get("address-pool", ""), "interface": sv.get("interface", ""),
                    "ranges": ranges, "lease": ros_seconds(sv.get("lease-time"))})
    return out


def leases(mt, fresh=10):
    """The router's own DHCP leases for the box's DHCP leases page (its customers get their addresses from the router,
    TapTap K). Read at most every `fresh` seconds per router, so a page refreshing itself every 15 s for several
    people costs the router one read. → {"rows": [...], "error": "", "at": datetime}"""
    from django.core.cache import cache
    from django.utils import timezone

    from . import routeros
    key = f"ehs:mt:leases:{mt.pk}"
    got = cache.get(key)
    if got is not None:
        return got
    pools_key = f"ehs:mt:dhcp-pools:{mt.pk}"
    out = {"rows": [], "error": "", "at": timezone.now(), "pools": cache.get(pools_key) or []}
    try:
        with routeros.api(mt, timeout=8) as c:
            if cache.get(pools_key) is None:            # its DHCP servers' pools and lease times: kept 10 minutes
                out["pools"] = dhcp_pools(c)
                cache.set(pools_key, out["pools"], 600)
            for l in _rows(c, "/ip/dhcp-server/lease"):
                if not l.get("address"):
                    continue
                out["rows"].append({
                    "ip": l.get("active-address") or l.get("address"), "mac": (l.get("active-mac-address")
                                                                                or l.get("mac-address") or "").lower(),
                    "hostname": l.get("host-name") or l.get("comment") or "", "server": l.get("server", ""),
                    "status": l.get("status", ""), "expires": l.get("expires-after", ""),
                    "last_seen": l.get("last-seen", ""), "static": l.get("dynamic") != "true",
                    "blocked": l.get("block-access", l.get("blocked")) in ("true", "yes"), "disabled": l.get("disabled") == "true",
                    "comment": l.get("comment", ""), "id": l.get("id") or l.get(".id", "")})
    except Exception as e:                                      # noqa: BLE001 — offline: say so on the page
        out["error"] = routeros.router_message(e)
    out["rows"].sort(key=lambda x: (x["status"] != "bound", _ipkey(x["ip"])))
    cache.set(key, out, fresh if not out["error"] else 30)
    return out
