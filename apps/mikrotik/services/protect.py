"""EasyHotSpot Shield for MikroTik: a firewall + DDoS pack the box keeps on the router, and the blocklist
that ties every router and the box together.

* The pack is a list of RouterOS rules, each commented "EHS Shield: …", placed at the top of its chain so
  your own rules can't let attacks past it.  Applying again replaces it; removing takes exactly these
  rules away and nothing else.
* Attackers are dropped in /ip firewall raw (before connection tracking): the cheapest drop a MikroTik
  has, so a flood costs as little CPU as possible.
* One blocklist for all: the box's Shield blocks (from its IDS, from flow analysis, from any router's own
  detections) are pushed to every router as the address-list ehs-blocked.  An attacker caught at one site
  is dropped at all of them — and at the box.
* The router's own detectors (port scans, password guessing) fill ehs-scanners / ehs-bruteforce; the box
  reads those lists and raises Shield events, so they count towards blocks everywhere.
"""
import datetime
import ipaddress
import logging
import os
import re

from django.conf import settings
from django.utils import timezone

from .routeros import RouterError, api

log = logging.getLogger("ehs.mikrotik")
TAG = "EHS Shield"
LISTS = ("ehs-blocked", "ehs-threats", "ehs-scanners", "ehs-bruteforce")

DEFAULTS = {
    "services": True,       # router's own services (Winbox, SSH, API, web, DNS, SNMP…) closed from the internet
    "syn": True,            # SYN-flood limit towards the router
    "syn_rate": 400,        # new connections per second before dropping
    "icmp": True,           # ping flood limit
    "scan": True,           # port-scan detection → ehs-scanners (dropped for a day)
    "brute": True,          # password guessing on SSH / Winbox / Telnet / FTP → ehs-bruteforce
    "invalid": True,        # drop invalid connections
    "conn_limit": 300,      # connections per hotspot device (0 = off)
    "worms": True,          # block Windows file sharing / RPC from customers to the internet
    "threats": False,       # known attacker networks (Spamhaus DROP) on the router
}
ROUTER_PORTS_TCP = "21,22,23,80,443,8291,8728,8729,2000"
ROUTER_PORTS_UDP = "53,123,161,1900,5678"


def options(mt):
    return {**DEFAULTS, **(mt.shield or {})}


def wan_of(conn, mt):
    """The interface of the active default route (or the one set on the router page)."""
    if mt.wan_interface:
        return mt.wan_interface
    for r in conn.get_resource("/ip/route").get():
        if r.get("dst-address") == "0.0.0.0/0" and r.get("active", "true") == "true":
            gw = r.get("immediate-gw") or r.get("gateway-status") or r.get("gateway") or ""
            m = re.search(r"%([\w.\-]+)", gw) or re.search(r"reachable (?:via\s+)?([\w.\-]+)", gw)
            if m:
                return m.group(1)
    raise RouterError("Could not find the router's internet interface — set it under Protection → Internet side.")


def build(o, wan, box=None, mac=None):
    """The pack, in order: [(menu, args), …].  `wan` is an interface name, `box` this box's address as the
    router sees it — always let in first, so the pack can never cut the box off from the router."""
    W = {"in-interface": wan}
    NB = {"src-address": f"!{box}"} if box else {}    # the detectors never count this box
    filt, raw = [], []

    def f(purpose, **kw):
        filt.append(("/ip/firewall/filter", {**kw, "comment": f"{TAG}: {purpose}"}))

    def r(purpose, **kw):
        raw.append(("/ip/firewall/raw", {**kw, "comment": f"{TAG}: {purpose}"}))

    # raw: drop known attackers before connection tracking (cheapest possible drop). This box first: a box on the
    # router's internet side that retried a login a few times must never end up on one of the drop lists below —
    # raw runs before the filter's "this box manages the router", so a listed box was cut off for a day.
    if box:
        r("this box is never dropped", chain="prerouting", **{"src-address": box}, action="accept")
    if mac:     # on the router's own network: by its MAC too — the box's DHCP address changes with every reinstall
        r("this box is never dropped (MAC)", chain="prerouting", **{"src-mac-address": mac}, action="accept")
    r("drop blocked attackers", chain="prerouting", **{"src-address-list": "ehs-blocked"}, action="drop")
    if o["scan"]:
        r("drop port scanners", chain="prerouting", **{"src-address-list": "ehs-scanners"}, action="drop")
    if o["brute"]:
        r("drop password guessers", chain="prerouting", **{"src-address-list": "ehs-bruteforce"}, action="drop")
    if o["threats"]:
        r("drop known attacker networks", chain="prerouting", **{"src-address-list": "ehs-threats"}, action="drop")

    # input: the router itself
    if box:
        f("this box manages the router", chain="input", **{"src-address": box}, action="accept")
    if mac:
        f("this box manages the router (MAC)", chain="input", **{"src-mac-address": mac}, action="accept")
    f("accept established", chain="input", **{"connection-state": "established,related,untracked"}, action="accept")
    if o["invalid"]:
        f("drop invalid", chain="input", **{"connection-state": "invalid"}, action="drop")
    if o["scan"]:
        f("detect port scans", chain="input", **W, **NB, protocol="tcp", psd="21,3s,3,1",
          action="add-src-to-address-list", **{"address-list": "ehs-scanners", "address-list-timeout": "1d"})
    if o["brute"]:
        bf = {"protocol": "tcp", "dst-port": "21,22,23,8291", "connection-state": "new"}
        f("password guessing: 4th try → blocked 1 day", chain="input", **bf, **{"src-address-list": "ehs-bf3"},
          action="add-src-to-address-list", **{"address-list": "ehs-bruteforce", "address-list-timeout": "1d"})
        f("password guessing: 3rd try", chain="input", **bf, **{"src-address-list": "ehs-bf2"},
          action="add-src-to-address-list", **{"address-list": "ehs-bf3", "address-list-timeout": "1m"})
        f("password guessing: 2nd try", chain="input", **bf, **{"src-address-list": "ehs-bf1"},
          action="add-src-to-address-list", **{"address-list": "ehs-bf2", "address-list-timeout": "1m"})
        f("password guessing: 1st try", chain="input", **bf, **W, **NB,
          action="add-src-to-address-list", **{"address-list": "ehs-bf1", "address-list-timeout": "1m"})
    if o["syn"]:
        f("SYN flood: within limit", chain="input", protocol="tcp", **{"tcp-flags": "syn,!ack", "connection-state": "new"},
          limit=f"{int(o['syn_rate'])},5:packet", action="jump", **{"jump-target": "ehs-syn-ok"})
        f("SYN flood: over limit → drop", chain="input", protocol="tcp", **{"tcp-flags": "syn,!ack", "connection-state": "new"},
          action="drop")
        f("SYN flood: allowed", chain="ehs-syn-ok", action="return")
    if o["icmp"]:
        f("ping: within limit", chain="input", protocol="icmp", limit="50,10:packet", action="accept")
        f("ping flood → drop", chain="input", protocol="icmp", action="drop")
    if o["services"]:
        f("router services closed from the internet (TCP)", chain="input", **W, protocol="tcp",
          **{"dst-port": ROUTER_PORTS_TCP}, action="drop")
        f("router services closed from the internet (UDP, stops DNS amplification)", chain="input", **W,
          protocol="udp", **{"dst-port": ROUTER_PORTS_UDP}, action="drop")

    # forward: customers' traffic through the router
    f("accept established (forward)", chain="forward", **{"connection-state": "established,related,untracked"},
      action="accept")
    if o["invalid"]:
        f("drop invalid (forward)", chain="forward", **{"connection-state": "invalid"}, action="drop")
    if o["conn_limit"]:
        f(f"max {int(o['conn_limit'])} connections per device", chain="forward", protocol="tcp",
          **{"in-interface": f"!{wan}", "tcp-flags": "syn", "connection-limit": f"{int(o['conn_limit'])},32"}, action="drop")
    if o["worms"]:
        f("no Windows file sharing to the internet (worms)", chain="forward", protocol="tcp",
          **{"out-interface": wan, "dst-port": "135,137-139,445"}, action="drop")
        f("no NetBIOS to the internet", chain="forward", protocol="udp", **{"out-interface": wan, "dst-port": "137-138"},
          action="drop")
    return raw + filt


def _remove_tagged(conn, path):
    res = conn.get_resource(path)
    n = 0
    for row in res.get():
        if (row.get("comment") or "").startswith(TAG):
            res.remove(id=row["id"])
            n += 1
    return n


def _add_on_top(conn, path, args, chain_first):
    """Add before the first rule of the chain that is not ours, so the pack sits on top."""
    res = conn.get_resource(path)
    first = chain_first.get((path, args.get("chain")))
    if first:
        res.add(**{**args, "place-before": first})
    else:
        res.add(**args)


# Ports nobody legitimate knocks on from the internet: touching one means scanning.  Used where the router
# has no `psd` matcher (some RouterOS builds, CHR images and simulators lack it).
TRAP_PORTS = "445,1433,1521,2375,3306,3389,5432,5900,6379,9200,11211,27017"


def _variants(args):
    """Ways to say the same rule, best first — RouterOS versions disagree on a few parameters."""
    yield args
    if "psd" in args:
        alt = {k: v for k, v in args.items() if k != "psd"}
        alt.update({"dst-port": TRAP_PORTS, "connection-state": "new",
                    "comment": args["comment"].replace("detect port scans", "detect port scans (trap ports)")})
        yield alt
    if "limit" in args:
        rate, _, rest = args["limit"].partition(",")
        if "/" not in rate:
            yield {**args, "limit": f"{rate}/1s,{rest}"}


def _unsupported(e):
    m = str(e).lower()
    return any(x in m for x in ("unknown parameter", "no such", "invalid value", "expected end of command",
                                "input does not match"))


def apply(mt):
    """Put the pack on the router.  Returns (rules added, protections this router can't do)."""
    o = options(mt)
    from .routeros import box_address
    box = mt.box_address or box_address(mt)
    skipped = []
    with api(mt, timeout=20) as c:
        wan = wan_of(c, mt)
        from .adopt import box_mac_for
        try:
            mac = box_mac_for(mt.host)
        except Exception:                               # noqa: BLE001
            mac = None
        rules = build(o, wan, box, mac=mac)
        for path in ("/ip/firewall/filter", "/ip/firewall/raw"):
            _remove_tagged(c, path)
        chain_first = {}
        for path in ("/ip/firewall/filter", "/ip/firewall/raw"):
            for row in c.get_resource(path).get():
                key = (path, row.get("chain"))
                if key not in chain_first and not (row.get("comment") or "").startswith(TAG):
                    chain_first[key] = row["id"]
        added = 0
        for path, args in rules:
            last = None
            for v in _variants(args):
                try:
                    _add_on_top(c, path, v, chain_first)
                    added += 1
                    last = None
                    break
                except Exception as e:          # this RouterOS doesn't know a parameter: try the next way
                    last = e
                    if not _unsupported(e):
                        break
            if last is not None:
                if not _unsupported(last):
                    raise last
                skipped.append(args["comment"][len(TAG) + 2:])
                log.info("shield on %s: skipped %r: %s", mt.name, args["comment"], last)
    mt.shield_on = True
    mt.shield = o
    mt.wan_interface = mt.wan_interface or wan
    mt.setup = {**(mt.setup or {}), "shield_skipped": skipped}
    mt.save()
    sync_lists(mt)
    return added, skipped


def remove(mt):
    with api(mt, timeout=20) as c:
        n = sum(_remove_tagged(c, p) for p in ("/ip/firewall/filter", "/ip/firewall/raw"))
        al = c.get_resource("/ip/firewall/address-list")
        for row in al.get():
            if row.get("list") in LISTS + ("ehs-bf1", "ehs-bf2", "ehs-bf3"):
                al.remove(id=row["id"])
    mt.shield_on = False
    mt.shield_stats = {}
    mt.save()
    return n


# ------------------------------------------------------------------ one blocklist for all
def _threats():
    """Spamhaus DROP (networks run by criminals), refreshed by the daily task; empty until then."""
    path = os.path.join(settings.DATA_DIR, "threats", "spamhaus-drop.txt")
    try:
        with open(path) as f:
            return [ln.split(";")[0].strip() for ln in f if ln.strip() and not ln.startswith(";")][:2000]
    except OSError:
        return []


def refresh_threats():
    import requests
    r = requests.get("https://www.spamhaus.org/drop/drop.txt", timeout=30,
                     headers={"User-Agent": "EasyHotSpot"})
    r.raise_for_status()
    nets = [ln.split(";")[0].strip() for ln in r.text.splitlines() if ln.strip() and not ln.startswith(";")]
    for n in nets:
        ipaddress.ip_network(n)                       # refuse anything that isn't a list of networks
    d = os.path.join(settings.DATA_DIR, "threats")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "spamhaus-drop.txt"), "w") as f:
        f.write(r.text)
    return len(nets)


def customer_nets(mt):
    """The networks this router hands its own customers (its DHCP, its hotspot, what Traffic Flow learnt)."""
    st = mt.setup or {}
    out = []
    for n in list(st.get("customer_nets") or []) + list((st.get("dhcp_watch") or {}).get("nets") or []) \
            + list(st.get("lan_nets") or []):
        try:
            net = ipaddress.ip_network(str(n), strict=False)
        except ValueError:
            continue
        if net.prefixlen >= 8 and net not in out:
            out.append(net)
    return out


def customer_of(ip):
    """The router whose own customer `ip` is (an address its DHCP or hotspot gave), or None."""
    from ..models import MikroTik
    try:
        a = ipaddress.ip_address(str(ip))
    except ValueError:
        return None
    for mt in MikroTik.objects.filter(enabled=True):
        if any(a in n for n in customer_nets(mt)):
            return mt
    return None


def _customers(ips):
    """The addresses in `ips` that are some router's own customers."""
    from ..models import MikroTik
    nets = [n for mt in MikroTik.objects.filter(enabled=True) for n in customer_nets(mt)]
    out = set()
    for ip in ips:
        try:
            a = ipaddress.ip_address(str(ip))
        except ValueError:
            continue
        if any(a in n for n in nets):
            out.add(ip)
    return out


def release_customers():
    """Automatic blocks (IDS, Traffic Flow, the AI) on a router's own customers are lifted: a phone behind a router
    is paused by hand only, never cut off by a guess (TapTap K, 18 Dec 2026). → how many."""
    from apps.security.models import BlockedHost
    from apps.security.services.response import unblock
    auto = list(BlockedHost.objects.filter(active=True, kind="ip", by__in=("auto", "ai")))
    mine = _customers({b.ip for b in auto})
    n = 0
    for b in auto:
        if b.ip in mine:
            n += unblock(b, by="a router's own customer")
    return n


def wanted():
    from apps.security.models import BlockedHost
    release_customers()
    return {"ehs-blocked": {b.ip for b in BlockedHost.objects.filter(active=True, kind="ip")}}


def sync_lists(mt, want=None):
    """Make the router's ehs-blocked (and ehs-threats) lists match the box — only the differences travel.
    A watch-only router gets nothing new: what the box put there earlier is only taken away."""
    want = {k: set(v) for k, v in (want or wanted()).items()}
    never = {a for a in (mt.host, mt.box_address, mt.nas_ip) if a}       # never block the box or the router itself
    want["ehs-blocked"] = want.get("ehs-blocked", set()) - never
    watch_only = mt.mode == "monitor"
    if options(mt)["threats"] and not watch_only:
        want["ehs-threats"] = set(_threats())
    added = removed = 0
    with api(mt, timeout=20) as c:
        al = c.get_resource("/ip/firewall/address-list")
        have = {}
        for row in al.get():
            if row.get("list") in want:
                have.setdefault(row["list"], {})[row.get("address")] = row["id"]
        for lst, addrs in want.items():
            cur = have.get(lst, {})
            if not watch_only:
                for a in sorted(addrs - set(cur)):
                    al.add(list=lst, address=a, comment=TAG)
                    added += 1
            for a in sorted(set(cur) - addrs):
                al.remove(id=cur[a])
                removed += 1
    return added, removed


BLOCK_LISTS = LISTS + ("ehs-bf1", "ehs-bf2", "ehs-bf3")
WHY = {"ehs-blocked": "the box's blocklist", "ehs-threats": "known attacker network",
       "ehs-scanners": "port scan, caught by the router", "ehs-bruteforce": "password guessing, caught by the router",
       "ehs-bf1": "password try 1", "ehs-bf2": "password try 2", "ehs-bf3": "password try 3"}


def blocked_on(mt):
    """Everything the box's protections block on this router right now: [{id, menu, list, address, why, timeout,
    customer}] — the Shield lists (not the thousands of attacker networks) and DHCP watch's MAC blocks."""
    from . import dhcp_watch
    nets = customer_nets(mt)
    out = []

    def cust(addr):
        try:
            return any(ipaddress.ip_address(addr.split("/")[0]) in n for n in nets)
        except ValueError:
            return False

    with api(mt, timeout=20) as c:
        for row in c.get_resource("/ip/firewall/address-list").get():
            lst = row.get("list")
            if lst in BLOCK_LISTS and lst != "ehs-threats":
                addr = row.get("address") or ""
                out.append({"id": row["id"], "menu": "address-list", "list": lst, "address": addr,
                            "why": WHY.get(lst, lst), "timeout": row.get("timeout") or "", "customer": cust(addr)})
        try:
            for row in c.get_resource("/interface/bridge/filter").get():
                com = row.get("comment") or ""
                if com.startswith(dhcp_watch.FILTER):
                    mac = (row.get("src-mac-address") or "").split("/")[0]
                    out.append({"id": row["id"], "menu": "bridge-filter", "list": "dhcp-watch", "address": mac,
                                "why": "DHCP answers dropped (DHCP watch)" + com[len(dhcp_watch.FILTER):],
                                "timeout": "", "customer": False})
        except Exception:                                   # noqa: BLE001 — no bridge on this router
            pass
    return sorted(out, key=lambda r: (not r["customer"], r["list"], r["address"]))


def unblock_on(mt, address="all", by="admin"):
    """Take `address` (an IP, a MAC, or "all") off every block the box's protections keep on this router, and off the
    box's own blocklist so it is not pushed back. Allowed on a watch-only router too: it only removes what the box
    put there. → [addresses unblocked]"""
    from apps.security.models import BlockedHost
    from apps.security.services.response import unblock
    want = str(address or "all").strip()
    done = []
    rows = blocked_on(mt)
    with api(mt, timeout=20) as c:
        res = {"address-list": c.get_resource("/ip/firewall/address-list"),
               "bridge-filter": c.get_resource("/interface/bridge/filter")}
        for r in rows:
            if want != "all" and r["address"].split("/")[0].upper() != want.upper():
                continue
            try:
                res[r["menu"]].remove(id=r["id"])
                done.append(r["address"])
            except Exception as e:                          # noqa: BLE001
                log.warning("unblock %s on %s: %s", r["address"], mt.name, e)
    ips = {a for a in done if "." in a} | ({want} if want != "all" and "." in want else set())
    for bh in BlockedHost.objects.filter(active=True, ip__in=ips):
        unblock(bh, by=by)
    return sorted(set(done))


def harvest(mt):
    """Read what the router caught by itself (scanners, password guessers) and the pack's counters."""
    from apps.security.services.ingest import record
    caught = []
    stats = {}
    with api(mt, timeout=15) as c:
        for row in c.get_resource("/ip/firewall/address-list").get():
            if row.get("list") in ("ehs-scanners", "ehs-bruteforce"):
                caught.append((row["list"], row.get("address"), row.get("creation-time", "")))
        for path in ("/ip/firewall/filter", "/ip/firewall/raw"):
            for row in c.get_resource(path).get():
                com = row.get("comment") or ""
                if com.startswith(TAG):
                    stats[com[len(TAG) + 2:]] = {"packets": int(row.get("packets") or 0), "bytes": int(row.get("bytes") or 0)}
    seen = set((mt.shield_stats or {}).get("_caught", []))
    new = 0
    for lst, ip, _ in caught:
        key = f"{lst}:{ip}"
        if key in seen:
            continue
        seen.add(key)
        new += 1
        kind = "Port scan" if lst == "ehs-scanners" else "Password guessing"
        record({"source": "mikrotik", "severity": 2, "category": "Attack on a MikroTik",
                "signature": f"{kind} against {mt.name} (caught by the router)", "src_ip": ip,
                "direction": "inbound", "action": "blocked"})
    stats["_caught"] = sorted(seen)[-500:]
    stats["_at"] = timezone.now().isoformat()
    mt.shield_stats = stats
    mt.save(update_fields=["shield_stats", "updated"])
    return new


def summary(mt):
    """For pages: dropped packets per protection, newest counters."""
    st = {k: v for k, v in (mt.shield_stats or {}).items() if not k.startswith("_")}
    return sorted(({"rule": k, **v} for k, v in st.items()), key=lambda x: -x["packets"])
