"""Following a router whose address changed (it gets its address by DHCP, and got another one).

The box knows each router by what doesn't change: its serial number, software ID and MAC addresses
(fingerprint(), kept in setup["fp"]), not by its address.  When the router stops answering, find() looks for
it, and every candidate address has to prove itself before the box sends it anything secret:

  where it looks                                      how a candidate proves it is this router
  1. hints: the address its RADIUS packets came from,
     or its own "I have a new address" call             a connected router (it has this box's RADIUS secret):
  2. the box's neighbour table and DHCP leases (its       a signed RADIUS probe on port 3799 — only the real
     MAC addresses)                                       router can sign the answer, and nothing secret is sent
  3. MikroTik neighbour discovery (MNDP, UDP 5678)        a watch-only router: its MAC address must be seen at
  4. a signed RADIUS probe across the network it was      that address by the box itself (neighbour table, DHCP
     on (connected routers only, up to 1024 addresses)    lease or discovery)

  … then a login with the router's own user, and its fingerprint must match.

moved() then updates everything that used the old address — the API, RADIUS (incoming and Disconnect/CoA),
the box's firewall (live, no Apply needed), Traffic Flow — and re-points the router's own RADIUS client.

A different router answering at the old address (two routers swapped addresses) is noticed by probe(), which
compares the fingerprint: the box never manages the wrong router.
"""
import contextlib
import ipaddress
import logging
import os
import socket
import struct
import time
import types

from django.core.cache import cache
from django.utils import timezone

log = logging.getLogger("ehs.mikrotik")
MNDP_PORT = 5678
MAX_SWEEP = 1024                    # at most a /22 is swept
FP_EVERY = 3600                     # the fingerprint is read again hourly
HINT_TTL = 900
PHYSICAL = ("ether", "wlan", "wifi", "wifiwave2", "sfp", "sfp-sfpplus", "lte", "w60g")
KEEP_MOVES = 20
SEEN_BY_BOX = ("the box's neighbour table", "the box's DHCP lease", "MikroTik discovery")


# ------------------------------------------------------------------ what doesn't change
def _rows(conn, path):
    try:
        return list(conn.get_resource(path).get())
    except Exception as e:                              # noqa: BLE001 — a menu this router lacks is not an error here
        log.info("fingerprint: %s unreadable (%s: %s)", path, type(e).__name__, str(e)[:160])
        return []


def _mac(m):
    m = (m or "").strip().lower().replace("-", ":")
    return m if len(m) == 17 and m != "00:00:00:00:00:00" else ""


def fingerprint(conn):
    """serial, software_id, macs (physical ports), identity, board — read in four short API calls."""
    fp = {}
    rb = (_rows(conn, "/system/routerboard") or [{}])[0]
    if rb.get("serial-number"):
        fp["serial"] = rb["serial-number"]
    lic = (_rows(conn, "/system/license") or [{}])[0]
    sid = lic.get("software-id") or lic.get("system-id")
    if sid:
        fp["software_id"] = sid
    macs = set()
    for i in _rows(conn, "/interface"):
        if (i.get("type") or "").split("-")[0] in [p.split("-")[0] for p in PHYSICAL] or \
                (i.get("name") or "").startswith(("ether", "wlan", "sfp", "wifi")):
            m = _mac(i.get("mac-address"))
            if m:
                macs.add(m)
    fp["macs"] = sorted(macs)
    fp["identity"] = ((_rows(conn, "/system/identity") or [{}])[0]).get("name", "")
    fp["board"] = ((_rows(conn, "/system/resource") or [{}])[0]).get("board-name", "")
    return fp


def same(known, seen):
    """True / False / None (can't tell) — is `seen` the router `known` describes?"""
    if not known or not seen:
        return None
    if known.get("serial") and seen.get("serial"):
        return known["serial"] == seen["serial"]
    if known.get("software_id") and seen.get("software_id"):
        return known["software_id"] == seen["software_id"]
    if known.get("macs") and seen.get("macs"):
        return bool(set(known["macs"]) & set(seen["macs"]))
    return None


def host_info(conn, host):
    """How the router got the address the box uses: its interface, network, static or DHCP (and from whom)."""
    info = {}
    nets = []
    for a in _rows(conn, "/ip/address"):
        if a.get("disabled") == "true" or "/" not in (a.get("address") or ""):
            continue
        with contextlib.suppress(ValueError):
            itf = ipaddress.IPv4Interface(a["address"])
            nets.append(str(itf.network))
            if str(itf.ip) == host:
                info = {"iface": a.get("interface", ""), "network": str(itf.network),
                        "dynamic": a.get("dynamic") == "true"}
    if info:
        for d in _rows(conn, "/ip/dhcp-client"):
            if d.get("interface") == info["iface"] and d.get("disabled") != "true":
                info.update({"dhcp": True, "dhcp_server": d.get("dhcp-server", ""),
                             "expires": d.get("expires-after", ""), "dhcp_id": d.get("id", ""),
                             "dhcp_script": bool((d.get("script") or "").strip())})
                info["dynamic"] = True
        for p in _rows(conn, "/interface/pppoe-client"):
            if p.get("name") == info.get("iface"):
                info["ppp"] = True
                info["dynamic"] = True
    return info, sorted(set(nets))


def _dhcp_nets(conn):
    """The networks the router's own DHCP servers hand out: its customers (the Shield never blocks them by itself)."""
    out = []
    with contextlib.suppress(Exception):
        for n in _rows(conn, "/ip/dhcp-server/network"):
            with contextlib.suppress(ValueError):
                out.append(str(ipaddress.IPv4Network(n.get("address") or "", strict=False)))
    return sorted(set(out))


def remember(mt, conn, save=True):
    """Store the fingerprint and how its address is given (called by probe hourly and by connect)."""
    fp = fingerprint(conn)
    info, nets = host_info(conn, mt.host)
    setup = dict(mt.setup or {})
    old = setup.get("fp")
    if old and same(old, fp) is False:
        raise WrongRouter(mt, fp)
    setup.update({"fp": fp, "fp_at": time.time(), "host_info": info, "networks": nets,
                  "customer_nets": _dhcp_nets(conn)})
    mt.setup = setup
    if save:
        type(mt).objects.filter(pk=mt.pk).update(setup=setup)
    return fp


class WrongRouter(Exception):
    """Another router answers at this router's address."""
    def __init__(self, mt, fp):
        self.fp = fp
        who = fp.get("identity") or "another router"
        super().__init__(f"{mt.host} is now a different router ({who}"
                         + (f", serial {fp['serial']}" if fp.get("serial") else "") + ") — the box is looking for "
                         f"{mt.name} elsewhere.")


def check(mt, conn):
    """Called by probe: is this still the same router?  Cheap (one or two short reads) — the whole fingerprint
    is read only hourly or when there is none yet."""
    setup = mt.setup or {}
    fp = setup.get("fp")
    if not fp or time.time() - float(setup.get("fp_at") or 0) > FP_EVERY:
        return remember(mt, conn, save=False)
    seen = {}
    if fp.get("serial"):
        seen["serial"] = ((_rows(conn, "/system/routerboard") or [{}])[0]).get("serial-number", "")
    elif fp.get("software_id"):
        lic = (_rows(conn, "/system/license") or [{}])[0]
        seen["software_id"] = lic.get("software-id") or lic.get("system-id") or ""
    if seen and not any(seen.values()):
        return fp
    if seen and same(fp, seen) is False:
        raise WrongRouter(mt, remember_free(conn))
    return fp


def remember_free(conn):
    with contextlib.suppress(Exception):
        return fingerprint(conn)
    return {}


# ------------------------------------------------------------------ proving a candidate
def _as(mt, ip):
    return types.SimpleNamespace(pk=mt.pk, name=mt.name, host=ip, username=mt.username, password=mt.password,
                                 api_port=mt.api_port, use_ssl=mt.use_ssl, setup=mt.setup)


def radius_proof(mt, ips, timeout=1.5):
    """Send a signed RADIUS Disconnect probe (for a session that doesn't exist) to each address; only the router
    holding this router's secret can sign the answer.  Returns the addresses that proved it."""
    from . import radius_codec as rc
    secret = mt.radius_secret.encode()
    ips = [ip for ip in dict.fromkeys(ips) if ip]
    if not ips:
        return []
    out = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
        sk.settimeout(0.2)
        sent = {}
        for ip in ips:
            data, req = rc.request(rc.DISCONNECT_REQUEST, secret,
                                   attrs=[(rc.USER_NAME, b"ehs-where-are-you"),
                                          (rc.ACCT_SESSION_ID, os.urandom(6).hex().encode())])
            with contextlib.suppress(OSError):
                sk.sendto(data, (ip, 3799))
                sent[ip] = req
        end = time.monotonic() + timeout
        while time.monotonic() < end and len(out) < len(sent):
            try:
                ans, (src, _) = sk.recvfrom(4096)
            except (socket.timeout, BlockingIOError):
                continue
            except OSError:
                break
            req = sent.get(src)
            if req and len(ans) >= 20 and ans[1] == req.id and ans[0] in (rc.DISCONNECT_ACK, rc.DISCONNECT_NAK) \
                    and rc.verify_response(ans, secret, req.authenticator) and src not in out:
                out.append(src)
    return out


def api_proof(mt, ip):
    """Log in at the address with the router's own user and compare fingerprints.  → the fingerprint, or None."""
    from .routeros import api
    try:
        with api(_as(mt, ip), timeout=5) as c:
            fp = fingerprint(c)
    except Exception as e:
        log.info("locate %s: %s is not it (%s)", mt.name, ip, e)
        return None
    known = (mt.setup or {}).get("fp")
    ok = same(known, fp)
    if ok is None:                    # nothing stored yet (an older box): the same name and model at least
        ok = bool(fp.get("identity")) and fp.get("identity") == mt.identity and (not mt.board or fp.get("board") == mt.board)
    return fp if ok else None


# ------------------------------------------------------------------ where to look
def hint(mt, ip, how):
    """Something suggests the router is at this address now (its RADIUS packets, its own call)."""
    if not ip or ip == mt.host:
        return
    key = f"mt:hint:{mt.pk}"
    hints = [h for h in (cache.get(key) or []) if h[0] != ip]
    cache.set(key, ([(ip, how)] + hints)[:6], HINT_TTL)
    if cache.add(f"mt:hint:busy:{mt.pk}", 1, 60):
        with contextlib.suppress(Exception):
            from ..tasks import relocate
            relocate.apply_async(args=[str(mt.pk)], countdown=1)


def _macs(mt):
    return set(((mt.setup or {}).get("fp") or {}).get("macs") or [])


def neighbours(mt):
    """(ip, how) from the box's own tables: the neighbour (ARP) table and its DHCP leases."""
    macs = _macs(mt)
    out = []
    if not macs:
        return out
    with contextlib.suppress(Exception):
        from agent import client as agent
        for r in agent.call("neighbors", timeout=5) or []:
            if (r.get("mac") or "").lower() in macs and r.get("ip"):
                out.append((r["ip"], "the box's neighbour table"))
    with contextlib.suppress(Exception):
        from apps.network.services import read_leases
        for r in read_leases():
            if (r.get("mac") or "").lower() in macs:
                out.append((r["ip"], "the box's DHCP lease"))
    return out


def parse_mndp(pkt, src=""):
    """One MNDP announcement → {mac, identity, version, platform, uptime, software_id, board, ipv6, ip, iface}."""
    if len(pkt) < 8:
        return None
    nb, i = {}, 4
    while i + 4 <= len(pkt):
        t, ln = struct.unpack("!HH", pkt[i:i + 4])
        v = pkt[i + 4:i + 4 + ln]
        i += 4 + ln
        if t == 1 and ln == 6:
            nb["mac"] = ":".join(f"{b:02x}" for b in v)
        elif t == 5:
            nb["identity"] = v.decode("utf-8", "replace")
        elif t == 7:
            nb["version"] = v.decode("utf-8", "replace")
        elif t == 8:
            nb["platform"] = v.decode("utf-8", "replace")
        elif t == 10 and ln == 4:
            nb["uptime"] = struct.unpack("<I", v)[0]
        elif t == 15 and ln == 16:
            nb["ipv6"] = socket.inet_ntop(socket.AF_INET6, v)
        elif t == 11:
            nb["software_id"] = v.decode("utf-8", "replace")
        elif t == 12:
            nb["board"] = v.decode("utf-8", "replace")
        elif t == 16:
            nb["iface"] = v.decode("utf-8", "replace")
        elif t == 17 and ln == 4:
            nb["ip"] = socket.inet_ntoa(v)
    if not nb.get("mac"):
        return None
    nb.setdefault("ip", src)
    return nb


def _broadcasts():
    out = {"255.255.255.255"}
    with contextlib.suppress(Exception):
        import psutil
        for name, addrs in psutil.net_if_addrs().items():
            if name == "lo":
                continue
            for a in addrs:
                if a.family == socket.AF_INET and a.broadcast:
                    out.add(a.broadcast)
    return sorted(out)


def mndp(wait=2.5):
    """Ask "MikroTiks, where are you?" (what WinBox's Neighbours tab does) and collect the answers."""
    found = {}
    sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with contextlib.suppress(AttributeError, OSError):
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sk.bind(("", MNDP_PORT))
        except OSError:
            sk.bind(("", 0))
        for b in _broadcasts():
            with contextlib.suppress(OSError):
                sk.sendto(b"\0\0\0\0", (b, MNDP_PORT))
        sk.settimeout(0.25)
        end = time.monotonic() + wait
        while time.monotonic() < end:
            try:
                data, (src, _) = sk.recvfrom(2048)
            except (socket.timeout, BlockingIOError):
                continue
            nb = parse_mndp(data, src)
            if nb:
                found[nb["mac"]] = nb
    except OSError as e:
        log.info("MNDP: %s", e)
    finally:
        sk.close()
    return list(found.values())


def discovered(mt, wait=2.5):
    fp = (mt.setup or {}).get("fp") or {}
    macs = set(fp.get("macs") or [])
    out = []
    for nb in mndp(wait):
        if nb["mac"] in macs or (fp.get("software_id") and nb.get("software_id") == fp["software_id"]):
            out.append((nb["ip"], "MikroTik discovery"))
    return out


def sweep_networks(mt):
    """The networks to probe: the router's own network towards the box (it knows it), else the box's network
    that held the old address."""
    nets = []
    info = (mt.setup or {}).get("host_info") or {}
    with contextlib.suppress(ValueError):
        if info.get("network"):
            nets.append(ipaddress.IPv4Network(info["network"]))
    with contextlib.suppress(Exception):
        import psutil
        old = ipaddress.IPv4Address(mt.host)
        for name, addrs in psutil.net_if_addrs().items():
            for a in addrs:
                if a.family == socket.AF_INET and a.netmask:
                    n = ipaddress.IPv4Network(f"{a.address}/{a.netmask}", strict=False)
                    if old in n and n.prefixlen < 32:
                        nets.append(n)
    with contextlib.suppress(ValueError):
        if not nets:
            nets.append(ipaddress.IPv4Network(f"{mt.host}/24", strict=False))
    out = []
    for n in nets:
        if n.num_addresses > MAX_SWEEP:          # a big network: the /22 around the old address
            n = ipaddress.IPv4Network(f"{mt.host}/22", strict=False)
        if n not in out:
            out.append(n)
    return out


def _taken():
    from ..models import MikroTik
    return set(MikroTik.objects.filter(enabled=True).values_list("host", flat=True))


def _box_own():
    own = set()
    with contextlib.suppress(Exception):
        import psutil
        for addrs in psutil.net_if_addrs().values():
            own |= {a.address for a in addrs if a.family == socket.AF_INET}
    return own


def find(mt, deep=True):
    """→ (new address, how it was found, fingerprint) or None.  Never sends credentials to an unproven address."""
    connected = mt.mode == "hotspot" and bool((mt.setup or {}).get("radius"))
    skip = (_taken() | {mt.host}) - {None, ""}
    tried = set()
    steps = [lambda: list(cache.get(f"mt:hint:{mt.pk}") or []), lambda: neighbours(mt)]
    if deep:
        steps.append(lambda: discovered(mt))
    seen_mac = {}
    for step in steps:
        cands = [(ip, how) for ip, how in step() if ip not in skip and ip not in tried]
        for ip, how in cands:
            seen_mac.setdefault(ip, how)
        if not cands:
            continue
        tried |= {ip for ip, _ in cands}
        if connected:
            ok = radius_proof(mt, [ip for ip, _ in cands])
        else:                              # watch-only: the box itself must have seen its MAC at that address
            ok = [ip for ip, how in cands if how in SEEN_BY_BOX]
        for ip in ok:
            fp = api_proof(mt, ip)
            if fp:
                return ip, dict(cands).get(ip, seen_mac.get(ip, "")), fp
    if deep and connected:
        own = _box_own()
        for net in sweep_networks(mt):
            ips = [str(h) for h in net.hosts() if str(h) not in skip and str(h) not in tried and str(h) not in own]
            for chunk in range(0, len(ips), 256):
                ok = radius_proof(mt, ips[chunk:chunk + 256], timeout=1.2)
                for ip in ok:
                    fp = api_proof(mt, ip)
                    if fp:
                        return ip, f"a signed probe across {net}", fp
                tried |= set(ips[chunk:chunk + 256])
    return None


# ------------------------------------------------------------------ after it moved
def moved(mt, ip, how="", fp=None, by="the box"):
    """The router is at `ip` now: update everything that used the old address."""
    from apps.core.models import audit
    old = mt.host
    setup = dict(mt.setup or {})
    moves = list(setup.get("moves") or [])
    moves.insert(0, {"at": timezone.now().isoformat(), "from": old, "to": ip, "how": how, "by": by})
    setup["moves"] = moves[:KEEP_MOVES]
    if fp:
        setup.update({"fp": fp, "fp_at": time.time()})
    if old in (setup.get("flow_from") or []):
        setup["flow_from"] = sorted({ip if a == old else a for a in setup["flow_from"]})
    setup.pop("lost", None)
    mt.host = ip
    if mt.nas_ip == old:
        mt.nas_ip = None
    mt.setup = setup
    mt.status, mt.error = "online", ""
    mt.save()
    cache.delete(f"mt:hint:{mt.pk}")
    log.warning("router %s moved %s → %s (%s)", mt.name, old, ip, how)
    with contextlib.suppress(Exception):
        audit(None, "mikrotik.moved", mt, old=old, new=ip, how=how)
    steps = {}
    if mt.mode == "hotspot" and mt.connected:            # its RADIUS client: the box's address, no stale src-address
        try:
            from .routeros import connect
            connect(mt)
            steps["router"] = "ok"
        except Exception as e:
            steps["router"] = str(e)[:200]
    with contextlib.suppress(Exception):
        from .routeros import probe
        probe(mt)
    steps["firewall"] = sync_firewall()
    return steps


def lost(mt, error):
    """The router didn't answer: remember since when (the page shows it)."""
    setup = dict(mt.setup or {})
    if not setup.get("lost"):
        setup["lost"] = {"since": timezone.now().isoformat(), "at": mt.host, "tries": 0}
    setup["lost"]["tries"] = int(setup["lost"].get("tries", 0)) + 1
    setup["lost"]["error"] = str(error)[:200]
    mt.setup = setup
    type(mt).objects.filter(pk=mt.pk).update(setup=setup)
    return setup["lost"]


def search(mt, force=False):
    """The poll's step for a router that stopped answering: quick looks every minute, the deep search (discovery
    and the signed probe sweep) on the 2nd miss and then every 3 minutes."""
    st = (mt.setup or {}).get("lost") or {}
    tries = int(st.get("tries") or 0)
    deep = force or tries == 2 or (tries > 2 and tries % 3 == 2)
    if not ((mt.setup or {}).get("fp") or mt.identity):
        return None                       # never reached: nothing to recognise it by
    key = f"mt:search:{mt.pk}"            # one search per router at a time: a deep one can outlast the minute
    if not cache.add(key, 1, 600) and not force:
        return None
    try:
        hit = find(mt, deep=deep)
    finally:
        cache.delete(key)
    if not hit:
        if deep:
            setup = dict(mt.setup or {})
            setup.setdefault("lost", {})["searched"] = timezone.now().isoformat()
            mt.setup = setup
            type(mt).objects.filter(pk=mt.pk).update(setup=setup)
        return None
    ip, how, fp = hit
    moved(mt, ip, how, fp)
    return ip, how


# ------------------------------------------------------------------ the box's firewall, live
def firewall_sets():
    """(nas, flows) for the firewall: every router's addresses, plus the DHCP network of a router that gets its
    address by DHCP — so its RADIUS still comes in the moment it gets a new address."""
    from apps.core.modules import is_enabled
    from ..models import MikroTik
    if not is_enabled("mikrotik"):
        return [], []
    nas, flows = [], []
    for m in MikroTik.objects.filter(enabled=True):
        setup = m.setup or {}
        addrs = [m.host, m.nas_ip, *(setup.get("addresses") or [])]
        if m.mode == "hotspot":
            nas += addrs
            info = setup.get("host_info") or {}
            if info.get("dynamic") and info.get("network"):
                with contextlib.suppress(ValueError):
                    n = ipaddress.IPv4Network(info["network"])
                    if n.num_addresses <= MAX_SWEEP:
                        nas.append(str(n))
        if m.flows_on and setup.get("flow_mode") != "counters":
            flows += [m.host, m.nas_ip, *(setup.get("flow_from") or [])]
    return _collapse(nas), _collapse(flows)


def cache_nets():
    """The customer networks of the routers whose web goes through the box's cache (services/router_cache.py)."""
    from apps.core.modules import is_enabled
    from ..models import MikroTik
    if not (is_enabled("mikrotik") and is_enabled("proxy")):
        return []
    nets = []
    for m in MikroTik.objects.filter(enabled=True, mode="hotspot"):
        st = (m.setup or {}).get("cache") or {}
        if st.get("on"):
            nets += list(st.get("nets") or [])
    return _collapse(nets)


PRIVATE = [ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]


def customers_of(mt):
    """The networks a router's hotspot customers are on (172.16.0.0/21…): its hotspot interfaces' addresses as the
    box last read them (portal_doctor.remember_hotspot, every 10 minutes), and the networks the box was told for the
    update cache and the metered hint. Only private networks of at most 65 536 addresses: never the internet."""
    setup = mt.setup or {}
    raw = [a.get("address") for a in ((setup.get("hotspot_view") or {}).get("addresses") or [])
           if str(a.get("disabled", "")).lower() not in ("true", "yes")]
    raw += list(((setup.get("cache") or {}).get("nets")) or []) + list(((setup.get("metered") or {}).get("nets")) or [])
    out = []
    for x in raw:
        with contextlib.suppress(ValueError, TypeError):
            n = ipaddress.IPv4Interface(str(x)).network
            if n.prefixlen >= 16 and any(n.subnet_of(p) for p in PRIVATE) and n not in out:
                out.append(n)
    return out


def customer_nets():
    """Every hotspot router's customer networks, for the box's firewall: phones that reach the box with their own
    address — the router routes them to the box without NAT — get its portal and the emergency app (tcp 80/443),
    like those that arrive as the router (mt_nas). Not the box's own networks."""
    from apps.core.modules import is_enabled
    from ..models import MikroTik
    if not is_enabled("mikrotik"):
        return []
    own = _own_nets()
    nets = []
    for m in MikroTik.objects.filter(enabled=True, mode="hotspot"):
        nets += [str(n) for n in customers_of(m) if not any(n.overlaps(o) for o in own)]
    return _collapse(nets)


def customer_routes():
    """[{"dst": net, "via": router}] — replies to a router's customers go back through that router, also when the
    box's own default route points elsewhere (its own internet line). The agent adds each only when the router's
    address is on a network the box is on itself (engine/routing.py router_route_cmds); a router far away is left."""
    from apps.core.modules import is_enabled
    from ..models import MikroTik
    if not is_enabled("mikrotik"):
        return []
    own = _own_nets()
    out = []
    for m in MikroTik.objects.filter(enabled=True, mode="hotspot").order_by("pk"):
        try:
            via = str(ipaddress.IPv4Address(str(m.host).strip()))
        except ValueError:
            continue
        for n in customers_of(m):
            if not any(n.overlaps(o) for o in own) and not any(r["dst"] == str(n) for r in out):
                out.append({"dst": str(n), "via": via})
    return out


def _own_nets():
    from apps.network.models import Network
    own = []
    for c in Network.objects.values_list("cidr", flat=True):
        with contextlib.suppress(ValueError, TypeError):
            own.append(ipaddress.IPv4Interface(str(c)).network)
    return own


def _collapse(items):
    nets = []
    for x in items:
        with contextlib.suppress(ValueError, TypeError):
            if x:
                nets.append(ipaddress.IPv4Network(str(x), strict=False))
    return [str(n.network_address) if n.prefixlen == 32 else str(n) for n in ipaddress.collapse_addresses(nets)]


def sync_firewall(force=False):
    """Push the sets to the firewall now; a box not yet applied with the sets falls back to "Apply needed"."""
    nas, flows = firewall_sets()
    key = "mt:fw:last"
    hs, routes = customer_nets(), customer_routes()
    if not force and cache.get(key) == (nas, flows, hs, routes):
        return "unchanged"
    try:
        from agent import client as agent
        agent.call("mt_sets", nas=nas, flows=flows, timeout=10)
        cache.set(key, (nas, flows, hs, routes), 3600)
        try:                                            # a box applied before these sets existed: Apply adds them
            agent.call("mt_sets", nas=nas, flows=flows, cache=cache_nets(), customers=hs, routes=routes, timeout=10)
        except Exception as e:                          # noqa: BLE001
            from apps.core.models import ApplianceSettings
            ApplianceSettings.objects.update(config_dirty=True)
            return f"apply needed for the cache and the routers' customers ({str(e)[:100]})"
        cache.delete("mt:fw:needs-apply")
        return "ok"
    except Exception as e:
        from apps.core.models import ApplianceSettings
        ApplianceSettings.objects.update(config_dirty=True)
        cache.set("mt:fw:needs-apply", str(e)[:200], None)
        return f"apply needed ({str(e)[:120]})"


# ------------------------------------------------------------------ the router's own "I moved" call
def hello_token(mt):
    import hashlib
    import hmac

    from django.conf import settings
    return hmac.new(settings.SECRET_KEY.encode(), f"mt-hello:{mt.pk}".encode(), hashlib.sha256).hexdigest()[:24]


HELLO = "ehs-moved"


def hello_script(mt, box):
    """RouterOS script: when the DHCP client binds a new address, tell the box (it then proves it's this router
    before using the address).  Never more than one call per new address; quiet when nothing changed."""
    info = (mt.setup or {}).get("host_info") or {}
    iface = info.get("iface") or ""
    url = f"http://{box}/mikrotik/hello/{mt.pk}/{hello_token(mt)}/"
    return ("# EasyHotSpot: tell the box this router's new address (managed by the box)\r\n"
            ":global ehsSaid\r\n"
            ":local a \"\"\r\n"
            f":do {{ :set a [/ip dhcp-client get [find interface=\"{iface}\"] address] }} on-error={{}}\r\n"
            ":if ([:len $a] > 0) do={\r\n"
            "  :local ip [:pick $a 0 [:find $a \"/\"]]\r\n"
            "  :if ($ip != $ehsSaid) do={\r\n"
            f"    :do {{ /tool fetch url=(\"{url}?ip=\" . $ip) keep-result=no; :set ehsSaid $ip }} on-error={{}}\r\n"
            "  }\r\n"
            "}\r\n")


def install_hello(mt, conn, box):
    """Put the script on the router: run by its DHCP client on every new lease (if that slot is free) and by a
    scheduler every 5 minutes (retries while the box was away).  Only for a router whose address is from DHCP."""
    info = (mt.setup or {}).get("host_info") or {}
    if not info.get("dhcp") or not info.get("iface"):
        remove_hello(conn)
        return False
    scripts = conn.get_resource("/system/script")
    src = hello_script(mt, box)
    mine = [s for s in scripts.get(name=HELLO) if s.get("name") == HELLO]
    if mine:
        scripts.set(id=mine[0]["id"], source=src, policy="read,write,test")
    else:
        scripts.add(name=HELLO, source=src, policy="read,write,test", comment="EasyHotSpot — do not edit")
    sch = conn.get_resource("/system/scheduler")
    if not [s for s in sch.get(name=HELLO) if s.get("name") == HELLO]:
        sch.add(name=HELLO, interval="5m", **{"on-event": f"/system script run {HELLO}"}, policy="read,write,test")
    dc = conn.get_resource("/ip/dhcp-client")
    for d in dc.get():
        if d.get("interface") != info["iface"]:
            continue
        cur = (d.get("script") or "").strip()
        ours = f":if ($bound=1) do={{ /system script run {HELLO} }}"
        if not cur or HELLO in cur:
            with contextlib.suppress(Exception):
                dc.set(id=d["id"], script=ours)
    return True


def remove_hello(conn):
    for path, key in (("/system/scheduler", "name"), ("/system/script", "name")):
        with contextlib.suppress(Exception):
            res = conn.get_resource(path)
            for r in res.get(name=HELLO):
                if r.get(key) == HELLO:
                    res.remove(id=r["id"])
    with contextlib.suppress(Exception):
        dc = conn.get_resource("/ip/dhcp-client")
        for d in dc.get():
            if HELLO in (d.get("script") or ""):
                dc.set(id=d["id"], script="")


def reserve(mt):
    """The box gives this router its address (DHCP on the box): keep it fixed with a reservation.
    → the StaticLease, or raises ValueError with why not."""
    from apps.network.models import Network, StaticLease
    info = (mt.setup or {}).get("host_info") or {}
    macs = set(((mt.setup or {}).get("fp") or {}).get("macs") or [])
    mac = ""
    with contextlib.suppress(Exception):
        from agent import client as agent
        for r in agent.call("neighbors", timeout=5) or []:
            if r.get("ip") == mt.host and (r.get("mac") or "").lower() in macs | {(r.get("mac") or "").lower()}:
                mac = r["mac"].lower()
    with contextlib.suppress(Exception):
        from apps.network.services import read_leases
        for r in read_leases():
            if r.get("ip") == mt.host:
                mac = r["mac"].lower()
    if not mac:
        raise ValueError("The box doesn't give this router its address — reserve it on the DHCP server that does"
                         + (f" ({info['dhcp_server']})" if info.get("dhcp_server") else "") + ".")
    addr = ipaddress.IPv4Address(mt.host)
    for n in Network.objects.filter(dhcp_enabled=True):
        if addr in ipaddress.IPv4Interface(n.cidr).network:
            lease, _ = StaticLease.objects.update_or_create(network=n, mac=mac, defaults={
                "ip": mt.host, "name": (mt.identity or mt.name)[:63]})
            from apps.core.models import ApplianceSettings
            ApplianceSettings.objects.update(config_dirty=True)
            return lease
    raise ValueError("None of the box's networks with DHCP holds this address.")
