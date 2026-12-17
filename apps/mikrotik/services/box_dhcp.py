"""The box hands out the addresses on a MikroTik's hotspot network; the router relays.

The box is not on the hotspot's own cable (it sits on the router's WAN side), so the router's DHCP server is
switched off and a DHCP relay takes its place on the hotspot interface:

    phone ──DHCP──▶ MikroTik relay (giaddr = the hotspot's gateway, 172.16.0.1) ──▶ box (dnsmasq) ──▶ back

The router stays the phones' gateway and DNS (its hotspot must see their traffic, and answers their DNS before
login); only the addresses come from the box. On the box: a DHCP range for that network (dnsmasq answers relayed
requests on the line towards the router), a route to the network via the router, and the box's firewall lets the
relay in (udp 67 from the router). On the router: the relay, its DHCP server off, the hotspot's address pool off
(an address pool on the hotspot server gives every phone a second address at login), ARP on the hotspot interface
normal (a phone the router never leased to must still be reachable), and its firewall lets the box's answers in.
Everything the router had is recorded in setup["box_dhcp"] and put back by disable().

The new range starts in the upper half of the router's old pool, so phones still holding a lease from the router
never meet a second phone with the same address.
"""
import contextlib
import ipaddress
import logging

from . import routeros
from .routeros import TAG

log = logging.getLogger("ehs.mikrotik")
RELAY = "ehs-relay"
FW = f"{TAG}: the box's DHCP answers (relay)"


def _yes(v):
    return str(v).lower() in ("true", "yes")


def _box_iface(box):
    import psutil
    for name, addrs in psutil.net_if_addrs().items():
        if any(a.family == 2 and a.address == box for a in addrs):
            return name
    return ""


def plan(c, mt):
    """What the box would serve: the hotspot interface, its network and gateway, the range."""
    servers = [s for s in routeros._rows(c, "/ip/hotspot") if not _yes(s.get("disabled"))]
    if mt.hotspot_profile:
        servers = [s for s in servers if s.get("profile") == mt.hotspot_profile] or servers
    if not servers:
        raise routeros.RouterError("The router has no hotspot server switched on.")
    iface = servers[0].get("interface")
    addr = next((a for a in routeros._rows(c, "/ip/address")
                 if a.get("interface") == iface and not _yes(a.get("disabled")) and a.get("address")), None)
    if not addr:
        raise routeros.RouterError(f"The hotspot interface {iface} has no address on the router.")
    net = ipaddress.IPv4Interface(addr["address"])
    gw = str(net.ip)
    dhcp = [d for d in routeros._rows(c, "/ip/dhcp-server") if d.get("interface") == iface]
    pools = {p.get("name"): p for p in routeros._rows(c, "/ip/pool")}
    lo, hi = None, None
    for d in dhcp:
        for part in ((pools.get(d.get("address-pool")) or {}).get("ranges") or "").split(","):
            if "-" in part:
                a, b = (ipaddress.IPv4Address(x.strip()) for x in part.split("-", 1))
                lo, hi = min(lo or a, a), max(hi or b, b)
    if lo is None:                                          # no pool: the whole network but the gateway
        hosts = list(net.network.hosts())
        lo, hi = hosts[0], hosts[-1]
    if lo <= net.ip <= hi:
        lo = max(lo, net.ip + 1)
    mid = ipaddress.IPv4Address((int(lo) + int(hi)) // 2 + 1)
    start = mid if hi > mid else lo                         # the upper half: old leases never collide
    return {"iface": iface, "gw": gw, "cidr": str(net.network), "netmask": str(net.netmask),
            "start": str(start), "end": str(hi), "lease": "1h", "dhcp_servers": [d.get("name") for d in dhcp],
            "servers": [s.get("name") for s in servers]}


def enable(mt, step=None, start="", end="", lease="", dns=""):
    step = step or (lambda name: None)
    from apps.core.models import ApplianceSettings
    step("Read the hotspot's network")
    box = routeros.box_address(mt)
    with routeros.api(mt, timeout=20) as c:
        p = plan(c, mt)
    if start:
        p["start"] = start
    if end:
        p["end"] = end
    if lease:
        p["lease"] = lease
    net = ipaddress.IPv4Network(p["cidr"])
    if ipaddress.IPv4Address(p["start"]) not in net or ipaddress.IPv4Address(p["end"]) not in net:
        raise routeros.RouterError(f"The range must be inside {p['cidr']}.")
    p.update({"on": True, "box": box, "box_iface": _box_iface(box), "router": mt.host,
              # who answers the phones' DNS once they are logged in: the box (its filtering, its cache, its records)
              # or the router. Before login the hotspot answers every phone's DNS itself, whatever this says.
              "dns": dns if dns in ("box", "router") else ((mt.setup or {}).get("box_dhcp") or {}).get("dns", "box")})
    old = (mt.setup or {}).get("box_dhcp") or {}
    p["undo"] = old.get("undo") or {}
    mt.setup = {**(mt.setup or {}), "box_dhcp": p}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)

    step(f"The box serves {p['start']} – {p['end']} (gateway {p['gw']}, DNS "
         f"{'the box ' + box if p['dns'] == 'box' else 'the router'})")
    ApplianceSettings.objects.update(config_dirty=True)
    applied = _apply_box()
    if not applied and hasattr(step, "note"):
        step.note("The box's own settings are waiting: press Apply in the box.")

    step("The router relays DHCP to the box")
    undo = p["undo"]
    with routeros.api(mt, timeout=20) as c:
        flt = c.get_resource("/ip/firewall/filter")
        if not any((r.get("comment") or "") == FW for r in flt.get()):
            first = next((r for r in flt.get() if not _yes(r.get("dynamic"))), None)
            args = {"chain": "input", "protocol": "udp", "src-address": box, "dst-port": "67",
                    "action": "accept", "comment": FW}
            if first:
                args["place-before"] = first["id"]
            flt.add(**args)
        rel = c.get_resource("/ip/dhcp-relay")
        mine = [r for r in rel.get() if r.get("name") == RELAY]
        args = {"interface": p["iface"], "dhcp-server": box, "local-address": p["gw"], "disabled": "no"}
        if mine:
            rel.set(id=mine[0]["id"], **args)
        else:
            rel.add(name=RELAY, **args)

        step("The router's own DHCP server off")
        srv = c.get_resource("/ip/dhcp-server")
        off = undo.setdefault("dhcp_off", [])
        for d in srv.get():
            if d.get("interface") == p["iface"] and not _yes(d.get("disabled")):
                srv.set(id=d["id"], disabled="yes")
                if d.get("name") not in off:
                    off.append(d.get("name"))

        step("One address per phone (the hotspot's address pool off)")
        hs = c.get_resource("/ip/hotspot")
        pools = undo.setdefault("hs_pool", {})
        for s in hs.get():
            if s.get("name") in p["servers"] and (s.get("address-pool") or "none") != "none":
                pools.setdefault(s.get("name"), s.get("address-pool"))
                hs.set(id=s["id"], **{"address-pool": "none"})

        for path in ("/interface/bridge", "/interface/ethernet", "/interface/vlan"):
            with contextlib.suppress(Exception):
                res = c.get_resource(path)
                for i in res.get():
                    if i.get("name") == p["iface"] and i.get("arp") == "reply-only":
                        undo["arp"] = {"path": path, "value": "reply-only"}
                        res.set(id=i["id"], arp="enabled")
    p["undo"] = undo
    mt.setup = {**(mt.setup or {}), "box_dhcp": p}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    return (f"The box now gives the addresses on {p['iface']} ({p['start']} – {p['end']}, gateway {p['gw']}); "
            f"the router relays to {box}." + ("" if applied else " Press Apply in the box to finish.")), p


def disable(mt, step=None):
    step = step or (lambda name: None)
    p = (mt.setup or {}).get("box_dhcp") or {}
    undo = p.get("undo") or {}
    step("The router hands out addresses again")
    with routeros.api(mt, timeout=20) as c:
        srv = c.get_resource("/ip/dhcp-server")
        for d in srv.get():
            if d.get("name") in (undo.get("dhcp_off") or []):
                srv.set(id=d["id"], disabled="no")
        rel = c.get_resource("/ip/dhcp-relay")
        for r in rel.get():
            if r.get("name") == RELAY:
                rel.remove(id=r["id"])
        flt = c.get_resource("/ip/firewall/filter")
        for r in flt.get():
            if (r.get("comment") or "") == FW:
                flt.remove(id=r["id"])
        hs = c.get_resource("/ip/hotspot")
        for s in hs.get():
            if s.get("name") in (undo.get("hs_pool") or {}):
                hs.set(id=s["id"], **{"address-pool": undo["hs_pool"][s.get("name")]})
        a = undo.get("arp")
        if a:
            with contextlib.suppress(Exception):
                res = c.get_resource(a["path"])
                for i in res.get():
                    if i.get("name") == p.get("iface"):
                        res.set(id=i["id"], arp=a["value"])
    setup = dict(mt.setup or {})
    setup.pop("box_dhcp", None)
    mt.setup = setup
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    from apps.core.models import ApplianceSettings
    ApplianceSettings.objects.update(config_dirty=True)
    step("The box stops serving that network")
    _apply_box()
    return "The router hands out the addresses again; the box no longer does.", {}


def _apply_box():
    try:
        from apps.core.services.apply import apply_config
        apply_config(safe=False)
        return True
    except Exception as e:                                  # noqa: BLE001 — the owner presses Apply
        log.warning("apply after box DHCP change: %s", e)
        return False


def cfg():
    """For the box's configuration (config_builder): the networks it serves through a router's relay."""
    from ..models import MikroTik
    out = []
    for mt in MikroTik.objects.filter(enabled=True):
        p = (mt.setup or {}).get("box_dhcp") or {}
        if not p.get("on"):
            continue
        out.append({"tag": f"mt{str(mt.pk)[:8]}", "iface": p.get("box_iface") or "", "cidr": p["cidr"],
                    "start": p["start"], "end": p["end"], "netmask": p["netmask"], "lease": p.get("lease", "1h"),
                    "router": p["gw"], "dns": p.get("box") if p.get("dns", "box") == "box" and p.get("box") else p["gw"],
                    "dns_box": p.get("dns", "box") == "box", "via": mt.host})
    return out


def keep(c, mt, box, say, fix):
    """The relay names the box by its address now (portal_doctor.box_refs)."""
    p = (mt.setup or {}).get("box_dhcp") or {}
    if not p.get("on"):
        return
    rel = c.get_resource("/ip/dhcp-relay")
    rows = [r for r in rel.get() if r.get("name") == RELAY]
    if not rows:
        say("fail" if not fix else "warn", "The DHCP relay to the box is missing on the router",
            "Hotspot addresses › Box hands out addresses — switch it on again")
        return
    flt = c.get_resource("/ip/firewall/filter")
    moved = []
    for r in rows:
        if r.get("dhcp-server") != box or _yes(r.get("disabled")):
            moved.append(f"relay → {r.get('dhcp-server')}")
            if fix:
                rel.set(id=r["id"], **{"dhcp-server": box, "disabled": "no"})
    for r in flt.get():
        if (r.get("comment") or "") == FW and r.get("src-address") != box:
            moved.append(f"firewall {r.get('src-address')}")
            if fix:
                flt.set(id=r["id"], **{"src-address": box})
    if moved:
        say("fixed" if fix else "fail", "The DHCP relay named an old address of the box", "; ".join(moved) + f" → {box}")
    else:
        say("ok", "Phones get their addresses from the box", f"{p.get('start')} – {p.get('end')} via the router's relay")
